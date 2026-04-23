# Matrix-Ollama Bot

A Matrix bot that uses a locally-running **Ollama** LLM for replies, with
per-room conversation history stored in **SQLite** and full **E2EE** support
via `matrix-nio`.

```
┌─────────────────────────────────────────┐
│           Docker network: bot_net        │
│                                         │
│  ┌───────────┐      ┌────────────────┐  │
│  │  matrix-  │─────▶│    ollama      │  │
│  │  ollama-  │      │  :11434 (CPU)  │  │
│  │    bot    │      └────────────────┘  │
│  └─────┬─────┘                          │
│        │ /data (volume)                 │
│        ▼                                │
│  ┌───────────┐                          │
│  │  SQLite   │  bot.db + E2EE store     │
│  └───────────┘                          │
└─────────────────────────────────────────┘
         │
         ▼ (outbound HTTPS)
  Matrix homeserver (Synapse / Conduit)
```

---

## Prerequisites

- Debian LXC (or any Linux host) with **Docker** and **Docker Compose v2**
- A Matrix homeserver (self-hosted Synapse, Conduit, or matrix.org)
- A **dedicated bot account** on that homeserver

### Install Docker on Debian

```bash
curl -fsSL https://get.docker.com | sh
systemctl enable --now docker
```

---

## Quick start

```bash
# 1. Clone / copy the project
git clone https://github.com/you/matrix-ollama-bot.git
cd matrix-ollama-bot

# 2. Create your config
cp .env.example .env
$EDITOR .env          # fill in MATRIX_* credentials at minimum

# 3. Build and start everything
docker compose up -d

# 4. Watch the logs
docker compose logs -f bot
```

The `model-pull` service runs once and pulls the model defined by `OLLAMA_MODEL`
(default: `llama3`). After that it exits — `ollama` and `bot` keep running.

---

## Talking to the bot

| Scenario | How to trigger |
|---|---|
| **DM (1:1 room)** | Just send any message |
| **Group room** | Start your message with `!ai ` (configurable) |
| **Group room** | Or mention the bot's MXID anywhere in the message |

### Changing the model at runtime

The bot respects `OLLAMA_MODEL` from `.env`. To switch model:

```bash
# Pull the new model first
docker compose exec ollama ollama pull mistral

# Update .env
OLLAMA_MODEL=mistral

# Restart the bot (Ollama keeps running)
docker compose restart bot
```

---

## Data & persistence

| Path (in container) | Volume | Contents |
|---|---|---|
| `/data/bot.db` | `bot_data` | SQLite: message history, room config |
| `/data/store/` | `bot_data` | matrix-nio E2EE key store + session tokens |

**Backup:**
```bash
docker run --rm \
  -v matrix-ollama-bot_bot_data:/data:ro \
  -v $(pwd):/backup \
  alpine tar czf /backup/bot_data_$(date +%F).tar.gz /data
```

---

## Configuration reference

See `.env.example` — every variable is documented there.

Key variables:

| Variable | Default | Description |
|---|---|---|
| `MATRIX_HOMESERVER_URL` | — | **required** |
| `MATRIX_USER_ID` | — | **required** |
| `MATRIX_PASSWORD` | — | **required** |
| `OLLAMA_MODEL` | `llama3` | Any model available in Ollama |
| `BOT_COMMAND_PREFIX` | `!ai ` | Trigger prefix in group rooms |
| `BOT_CONTEXT_MESSAGES` | `20` | How many turns of history to include |
| `OLLAMA_TEMPERATURE` | `0.7` | 0 = deterministic, 1 = creative |
| `OLLAMA_CONTEXT_WINDOW` | `4096` | Token context window |

---

## Clearing a room's conversation history

Connect to the SQLite database directly:

```bash
docker compose exec -T bot \
  python -c "
from database import Database
db = Database('/data/bot.db')
n = db.clear_history('!roomid:example.com')
print(f'Deleted {n} messages')
"
```

---

## Troubleshooting

### Bot can't decrypt messages
- E2EE key exchange happens *after* the bot joins. Old messages sent before
  the bot joined cannot be decrypted — this is expected Matrix behaviour.
- Make sure the volume is **persistent** (`bot_data`) so keys survive restarts.

### `ollama` returns errors on first start
- The `model-pull` service waits for Ollama to be healthy before pulling.
  Check: `docker compose logs model-pull`

### LXC-specific: cgroups v2 memory limits
- If Docker resource limits cause issues on older Proxmox/LXC setups, remove
  the `deploy.resources` block from `docker-compose.yml`.

---

## Project layout

```
.
├── bot.py            # Main async bot loop + Ollama integration
├── config.py         # Dataclass config loaded from env
├── database.py       # SQLite layer (thread-safe)
├── requirements.txt
├── Dockerfile        # Multi-stage build; includes libolm for E2EE
├── docker-compose.yml
└── .env.example      # Copy to .env and fill in
```
