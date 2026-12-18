# Bot Telegram — Jacaré Achou 🐊

Posta ofertas **aprovadas** no canal público [@jacareachou](https://t.me/jacareachou)
usando o bot **@jacareachou_bot** (já criado e admin do canal) pela API oficial do Telegram.
Também responde `/start`, `/ofertas` e `/site` no privado.

## Regras embutidas no código

- **Dry-run é o padrão.** Sem `--post`, nada é enviado — só mostra o que postaria.
- **Token só da variável de ambiente** `TELEGRAM_BOT_TOKEN`. Nunca em arquivo, log ou chat.
- Só posta item com `"aprovado": true` na fila (aprovação humana, preço conferido).
- Toda mensagem leva **#publi** (trava no código: sem #publi, sem post).
- Validação: título, preço válido, link `https://` de loja conhecida
  (Shopee, Mercado Livre, Amazon, AliExpress, Magalu, KaBuM!, jacareachou.com.br).
- **Anti-duplicado** por 7 dias (link + título) e **limite diário** (padrão 5 posts/dia).
- Log em `bot.log`, sem segredos. Estado em `state.json` (não apagar: é o anti-duplicado).
- Sem dependências: só Python 3.10+ padrão. Nada de robô de WhatsApp/Mercado Livre.

## Arquivos

| Arquivo | Para quê |
|---|---|
| `bot.py` | O bot (postagem + comandos) |
| `ofertas.json` | Fila real de ofertas aprovadas (começa vazia) |
| `ofertas.example.json` | Modelo de preenchimento (exemplos com `aprovado: false`) |
| `.env.example` | Nomes das variáveis — **sem token real, nunca preencher aqui** |
| `requirements.txt` | Vazio de propósito (sem dependências) |
| `state.json` / `bot.log` | Criados ao rodar; fora do git (`.gitignore`) |

## Como testar sem postar (seguro, sem token)

```bash
cd telegram-bot
python3 bot.py --check     # valida a fila
python3 bot.py             # dry-run: mostra as mensagens que seriam postadas
```

Para ver uma mensagem de exemplo no dry-run, copie `ofertas.example.json`
para `ofertas.json`, troque pelos dados reais de uma oferta e mude
`"aprovado": true` só depois de conferir preço e link.

## Como o Bruno ativa depois (com o token guardado)

1. **Token no cofre, nunca no chat.** O token do @jacareachou_bot fica no cofre
   de senhas / variável de ambiente do lugar onde o bot vai rodar
   (ex.: secret do GitHub Actions, variável do servidor). Se um dia vazar,
   revogar na hora no @BotFather (`/revoke`) e gerar outro.
2. **Primeiro post de teste:** 1 oferta real aprovada na fila, conferir no dry-run,
   depois rodar uma vez:
   ```bash
   TELEGRAM_BOT_TOKEN=<vem do cofre/ambiente> python3 bot.py --post
   ```
   Conferir no canal se chegou certo (preço, link, #publi) antes de automatizar.
3. **Comandos no privado** (opcional, processo contínuo):
   ```bash
   TELEGRAM_BOT_TOKEN=<vem do cofre/ambiente> python3 bot.py --poll
   ```
   Sem um lugar rodando 24h, os comandos só respondem enquanto o processo estiver ligado.
   A postagem no canal **não** precisa do `--poll` — é uma rodada curta por vez.
4. **Automação futura:** agendar `bot.py --post` algumas vezes ao dia
   (cron/GitHub Actions) alimentando `ofertas.json` só com ofertas aprovadas.
   O limite diário e o anti-duplicado seguram o ritmo mesmo se agendar demais.

## Variáveis de ambiente (opcionais, exceto o token)

| Variável | Padrão | Uso |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — (obrigatória p/ postar) | Token do bot, só via cofre/ambiente |
| `TELEGRAM_CHANNEL` | `@jacareachou` | Canal de destino |
| `SITE_URL` | `https://jacareachou.com.br/` | Link nas respostas dos comandos |
| `DAILY_LIMIT` | `5` | Máximo de posts por dia |
| `DEDUP_DAYS` | `7` | Janela anti-duplicado |
| `QUEUE_FILE` / `STATE_FILE` / `LOG_FILE` | arquivos da pasta | Caminhos alternativos |

## Riscos e limites (honesto)

- **Preço muda rápido:** o bot posta o preço da fila; quem aprova precisa conferir
  na hora. A mensagem avisa que o preço pode mudar/acabar.
- **Imagem:** se o link da imagem falhar, o bot cai para texto puro automaticamente.
- **Permissão no canal:** o @jacareachou_bot precisa continuar admin do @jacareachou
  com permissão de postar; se perder, a API retorna erro e nada é marcado como postado.
- **Comandos 24h** exigem processo sempre ligado (servidor/Actions não serve p/ polling).
- **Fila é manual/aprovada:** o bot não caça oferta nem gera link de afiliado sozinho —
  isso continua no ciclo Jacaré Achou, com link oficial conferido.
- Apagar `state.json` zera o anti-duplicado e o contador do dia. Não apagar.
