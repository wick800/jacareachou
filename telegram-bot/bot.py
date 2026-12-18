#!/usr/bin/env python3
"""
Jacaré Achou — bot do Telegram (canal @jacareachou)

Segurança por desenho:
- O token vem SOMENTE da variável de ambiente TELEGRAM_BOT_TOKEN.
  Nunca coloque o token neste arquivo, na fila, em log ou em chat.
- Dry-run é o padrão: sem --post, NADA é enviado ao Telegram.
- Só posta oferta com "aprovado": true na fila (aprovação humana).
- Toda mensagem leva #publi (validado antes do envio).
- Anti-duplicado (7 dias) + limite diário + log sem segredos.

Sem dependências externas: só biblioteca padrão do Python 3.10+.

Uso:
  python3 bot.py                 # dry-run: valida a fila e mostra o que postaria
  python3 bot.py --check         # só valida a fila (não mostra mensagens inteiras)
  python3 bot.py --post          # posta de verdade (exige TELEGRAM_BOT_TOKEN no ambiente)
  python3 bot.py --poll          # responde /start /ofertas /site no privado (exige token)
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
TZ = ZoneInfo("America/Sao_Paulo")

# --- Configuração (ambiente, com padrões seguros) ---------------------------
CHANNEL = os.environ.get("TELEGRAM_CHANNEL", "@jacareachou").strip()
SITE_URL = os.environ.get("SITE_URL", "https://jacareachou.com.br/").strip()
DAILY_LIMIT = int(os.environ.get("DAILY_LIMIT", "5"))
DEDUP_DAYS = int(os.environ.get("DEDUP_DAYS", "7"))
QUEUE_FILE = Path(os.environ.get("QUEUE_FILE", BASE / "ofertas.json"))
STATE_FILE = Path(os.environ.get("STATE_FILE", BASE / "state.json"))
LOG_FILE = Path(os.environ.get("LOG_FILE", BASE / "bot.log"))

API_BASE = "https://api.telegram.org"
# Lojas aceitas nos links de oferta (domínio ou subdomínio).
ALLOWED_LINK_HOSTS = (
    "shopee.com.br", "s.shopee.com.br",
    "mercadolivre.com.br", "mercadolivre.com", "meli.la",
    "amazon.com.br", "amzn.to",
    "aliexpress.com", "magazineluiza.com.br", "kabum.com.br",
    "jacareachou.com.br",
)


def now() -> datetime:
    return datetime.now(TZ)


def log(msg: str) -> None:
    line = f"[{now().isoformat(timespec='seconds')}] {msg}"
    print(line, flush=True)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass  # log em arquivo é bônus; nunca derruba o bot


def get_token() -> str | None:
    """Token só do ambiente. Nunca registrar o valor em log/erro."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    return token or None


# --- Fila de ofertas ---------------------------------------------------------

def load_queue() -> list[dict]:
    if not QUEUE_FILE.exists():
        log(f"Fila não encontrada: {QUEUE_FILE} (crie a partir de ofertas.example.json)")
        return []
    try:
        data = json.loads(QUEUE_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        log(f"ERRO: fila com JSON inválido ({exc}). Nada será postado.")
        return []
    if isinstance(data, dict):
        data = data.get("ofertas", [])
    if not isinstance(data, list):
        log("ERRO: fila deve ser uma lista de ofertas. Nada será postado.")
        return []
    return [item for item in data if isinstance(item, dict)]


def parse_price(value) -> float | None:
    """Aceita 129.9, '129,90' ou 'R$ 129,90'. Retorna float ou None."""
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    if isinstance(value, str):
        cleaned = re.sub(r"[^0-9,.-]", "", value).replace(".", "").replace(",", ".")
        try:
            price = float(cleaned)
        except ValueError:
            return None
        return price if price > 0 else None
    return None


def fmt_price(value: float) -> str:
    return f"R$ {value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def valid_link(url: str) -> tuple[bool, str]:
    if not isinstance(url, str) or " " in url:
        return False, "link ausente ou com espaço"
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        return False, "link precisa ser https://"
    host = (parsed.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in ALLOWED_LINK_HOSTS):
        return False, f"domínio não permitido: {host or '(vazio)'}"
    return True, ""


def validate_offer(offer: dict) -> list[str]:
    """Retorna lista de problemas; vazia = oferta pronta."""
    problems: list[str] = []
    if offer.get("aprovado") is not True:
        problems.append('não aprovada ("aprovado": true é obrigatório)')
    titulo = str(offer.get("titulo", "")).strip()
    if len(titulo) < 8:
        problems.append("título ausente ou curto demais")
    if parse_price(offer.get("preco")) is None:
        problems.append("preço ausente/inválido (confira o preço antes de aprovar)")
    ok, why = valid_link(str(offer.get("link", "")))
    if not ok:
        problems.append(why)
    imagem = offer.get("imagem")
    if imagem:
        ok_img, why_img = valid_link(str(imagem))
        # Imagem pode vir de CDN da loja; exige https, sem prender ao allowlist.
        if not str(imagem).startswith("https://"):
            problems.append(f"imagem precisa ser https:// ({why_img})")
    return problems


def offer_key(offer: dict) -> str:
    """Chave anti-duplicado: link normalizado + título normalizado."""
    link = str(offer.get("link", "")).strip().lower()
    titulo = unicodedata.normalize("NFKD", str(offer.get("titulo", "")))
    titulo = "".join(c for c in titulo if not unicodedata.combining(c)).lower()
    titulo = re.sub(r"[^a-z0-9]+", " ", titulo).strip()
    return hashlib.sha256(f"{link}|{titulo}".encode()).hexdigest()[:24]


def build_message(offer: dict) -> str:
    titulo = html.escape(str(offer["titulo"]).strip())
    preco = parse_price(offer["preco"])
    antigo = parse_price(offer.get("preco_antigo"))
    loja = html.escape(str(offer.get("loja", "")).strip())
    cupom = html.escape(str(offer.get("cupom", "")).strip())
    link = html.escape(str(offer["link"]).strip(), quote=True)

    lines = [f"🐊 <b>{titulo}</b>", ""]
    if antigo and preco and antigo > preco:
        desconto = round((1 - preco / antigo) * 100)
        lines.append(f"💸 De <s>{fmt_price(antigo)}</s> por <b>{fmt_price(preco)}</b> (-{desconto}%)")
    else:
        lines.append(f"💸 <b>{fmt_price(preco)}</b>")
    if loja:
        lines.append(f"🏪 {loja}")
    if cupom:
        lines.append(f"🎟️ Cupom: <code>{cupom}</code>")
    lines += ["", f'👉 <a href="{link}">Pegar a oferta</a>',
              "⚠️ Preço conferido na hora da postagem; pode mudar ou acabar.",
              "#publi"]
    message = "\n".join(lines)
    assert "#publi" in message  # trava final: sem #publi, sem post
    return message


# --- Estado (anti-duplicado + limite diário) --------------------------------

def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(state, dict):
                state.setdefault("postados", [])
                state.setdefault("poll_offset", 0)
                return state
        except json.JSONDecodeError:
            log("AVISO: state.json inválido; começando estado novo (confira duplicados!).")
    return {"postados": [], "poll_offset": 0}


def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def posted_recently(state: dict, key: str) -> bool:
    cutoff = now() - timedelta(days=DEDUP_DAYS)
    for entry in state["postados"]:
        if entry.get("key") != key:
            continue
        try:
            when = datetime.fromisoformat(entry["em"])
        except (KeyError, ValueError):
            return True  # registro estranho: melhor não duplicar
        if when >= cutoff:
            return True
    return False


def posted_today(state: dict) -> int:
    today = now().date()
    count = 0
    for entry in state["postados"]:
        try:
            if datetime.fromisoformat(entry["em"]).date() == today:
                count += 1
        except (KeyError, ValueError):
            continue
    return count


# --- API oficial do Telegram --------------------------------------------------

def api_call(token: str, method: str, payload: dict, timeout: int = 30) -> dict:
    url = f"{API_BASE}/bot{token}/{method}"  # token nunca vai para log
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("description", "")
        except Exception:
            detail = ""
        return {"ok": False, "description": f"HTTP {exc.code} {detail}".strip()}
    except (urllib.error.URLError, TimeoutError) as exc:
        return {"ok": False, "description": f"rede: {exc.reason if hasattr(exc, 'reason') else exc}"}


def post_offer(token: str, offer: dict) -> tuple[bool, str]:
    message = build_message(offer)
    imagem = str(offer.get("imagem", "")).strip()
    if imagem.startswith("https://") and len(message) <= 1024:
        result = api_call(token, "sendPhoto", {
            "chat_id": CHANNEL, "photo": imagem,
            "caption": message, "parse_mode": "HTML",
        })
        if result.get("ok"):
            return True, "sendPhoto"
        log(f"sendPhoto falhou ({result.get('description')}); tentando texto puro.")
    result = api_call(token, "sendMessage", {
        "chat_id": CHANNEL, "text": message, "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": False},
    })
    if result.get("ok"):
        return True, "sendMessage"
    return False, str(result.get("description", "erro desconhecido"))


# --- Comandos no privado (/start /ofertas /site) ------------------------------

def reply_text(command: str, state: dict) -> str:
    if command == "/site":
        return f"🐊 Todos os achados aqui: {SITE_URL}\nCanal de ofertas: https://t.me/jacareachou"
    if command == "/ofertas":
        recent = state["postados"][-5:][::-1]
        if not recent:
            return (f"🐊 Ainda não postei ofertas por aqui.\n"
                    f"Veja os achados no site: {SITE_URL}")
        lines = ["🐊 Últimas ofertas postadas no canal:"]
        for entry in recent:
            lines.append(f"• {entry.get('titulo', 'oferta')} — {entry.get('link', SITE_URL)}")
        lines.append(f"\nMais achados: {SITE_URL}  #publi")
        return "\n".join(lines)
    return ("🐊 Fala! Sou o bot do Jacaré Achou.\n"
            "/ofertas — últimas ofertas do canal\n"
            f"/site — todos os achados em {SITE_URL}\n"
            "Canal: https://t.me/jacareachou")


def poll_commands(token: str) -> None:
    """Long polling simples. Só responde comandos conhecidos, sem expor dados."""
    state = load_state()
    log("Polling de comandos iniciado (/start /ofertas /site). Ctrl+C para parar.")
    while True:
        result = api_call(token, "getUpdates", {
            "offset": state["poll_offset"], "timeout": 25,
            "allowed_updates": ["message"],
        }, timeout=35)
        if not result.get("ok"):
            log(f"getUpdates falhou: {result.get('description')}; aguardando 5s.")
            time.sleep(5)
            continue
        for update in result.get("result", []):
            state["poll_offset"] = update["update_id"] + 1
            message = update.get("message") or {}
            text = str(message.get("text", "")).strip()
            chat_id = (message.get("chat") or {}).get("id")
            command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
            if chat_id and command in ("/start", "/ofertas", "/site", "/ajuda"):
                api_call(token, "sendMessage", {
                    "chat_id": chat_id,
                    "text": reply_text(command, state),
                    "link_preview_options": {"is_disabled": True},
                })
        save_state(state)


# --- Fluxo principal ----------------------------------------------------------

def run_queue(post: bool, check_only: bool) -> int:
    queue = load_queue()
    state = load_state()
    token = get_token()

    if post and not token:
        log("ERRO: --post exige TELEGRAM_BOT_TOKEN no ambiente. Nada foi postado.")
        log("Guarde o token em cofre/variável de ambiente — nunca em arquivo ou chat.")
        return 2

    mode = "POSTAGEM REAL" if post else ("CHECK" if check_only else "DRY-RUN (nada será enviado)")
    log(f"Modo: {mode} | canal {CHANNEL} | fila: {len(queue)} item(ns) | "
        f"limite diário: {DAILY_LIMIT} (já postados hoje: {posted_today(state)})")

    seen_in_queue: set[str] = set()
    ready = 0
    for offer in queue:
        titulo = str(offer.get("titulo", "(sem título)")).strip()
        problems = validate_offer(offer)
        if problems:
            log(f"PULADA '{titulo}': {'; '.join(problems)}")
            continue
        key = offer_key(offer)
        if key in seen_in_queue:
            log(f"PULADA '{titulo}': duplicada dentro da própria fila.")
            continue
        seen_in_queue.add(key)
        if posted_recently(state, key):
            log(f"PULADA '{titulo}': já postada nos últimos {DEDUP_DAYS} dias (anti-duplicado).")
            continue
        if posted_today(state) >= DAILY_LIMIT:
            log(f"Limite diário atingido ({DAILY_LIMIT}). '{titulo}' fica para amanhã.")
            break

        ready += 1
        if check_only:
            log(f"OK '{titulo}' — pronta para postar.")
            continue
        if not post:
            print("\n----- mensagem que SERIA postada -----")
            print(build_message(offer))
            print("--------------------------------------\n")
            # No dry-run, conta no limite simulado sem gravar estado.
            state["postados"].append({"key": key, "em": now().isoformat(),
                                       "titulo": titulo, "dry_run": True})
            continue

        ok, detail = post_offer(token, offer)
        if ok:
            state["postados"].append({
                "key": key, "em": now().isoformat(), "titulo": titulo,
                "link": str(offer["link"]).strip(), "via": detail,
            })
            save_state(state)  # grava a cada post: queda no meio não duplica
            log(f"POSTADA '{titulo}' via {detail}.")
            time.sleep(3)  # respiro anti-spam entre posts
        else:
            log(f"FALHOU '{titulo}': {detail}. Não marcada como postada; tente depois.")

    log(f"Fim. Ofertas prontas processadas: {ready}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Bot Jacaré Achou (Telegram)")
    parser.add_argument("--post", action="store_true",
                        help="posta de verdade (padrão é dry-run)")
    parser.add_argument("--check", action="store_true",
                        help="só valida a fila")
    parser.add_argument("--poll", action="store_true",
                        help="responde /start /ofertas /site (exige token)")
    args = parser.parse_args()

    if args.poll:
        token = get_token()
        if not token:
            log("ERRO: --poll exige TELEGRAM_BOT_TOKEN no ambiente.")
            return 2
        try:
            poll_commands(token)
        except KeyboardInterrupt:
            log("Polling encerrado.")
        return 0
    return run_queue(post=args.post, check_only=args.check)


if __name__ == "__main__":
    sys.exit(main())
