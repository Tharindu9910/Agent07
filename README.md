# Agentic Support Widget

An embeddable customer-support chat widget with a Python backend and its own
tool-calling agent: web chat, WhatsApp, OTP verification, customer records and
speech services.

## Layout

| Path | Contents |
| --- | --- |
| `apps/widget` | Preact web component, built to a single `widget.js` |
| `apps/whatsapp-worker` | Answers queued WhatsApp messages |
| `apps/realtime` | FastAPI WebSocket server that pushes replies to the widget |
| `services/auth` | Widget tokens and staff sign-in |
| `services/messaging` | Chat message handling |
| `services/customers` | Customer record functions |
| `services/otp` | One-time passcode send and verify |
| `services/whatsapp` | WhatsApp Cloud API webhook and sender |
| `services/speech` | Speech-to-text and text-to-speech (Deepgram), optional |
| `services/agent` | The agent: tool-calling loop, guarded tools and model providers |
| `libs/common` | Shared auth, HTTP, rate limits, OTP and outbound calls; `store/` is the data layer |
| `db` | PostgreSQL roles, migrations and the local Docker images |
| `scripts` | Packaging, migrations, cleanup, staff accounts and local demos |
| `tests` | Test suite for every service |

## Message flow

```
widget -> issue-token -> send-message -> agent <-> model
                                          |
                                          +-> guarded tools -> OTP, customer records
   ^                          |
   +------ realtime <---------+
```

The agent asks the model what to do, runs the tools it asks for and repeats until
it has an answer. It keeps the conversation in PostgreSQL (see
[docs/database.md](docs/database.md) and [docs/agent.md](docs/agent.md)). The model
is OpenAI's gpt-6-luna by default; Claude is also supported, and other providers
plug in behind one small interface.

## Security

Every endpoint needs one of three credentials: a widget session token, a staff
token with a role, or a short-lived service token signed with the calling
service's own key. No secret is shared between services. The full matrix and
threat model are in [docs/security.md](docs/security.md). Highlights:

- Session IDs are chosen by the server and travel only inside signed, origin-bound tokens.
- Staff sign in with Argon2-hashed passwords and lockout; roles are `agent` and `admin`.
- The model never chooses which conversation a tool acts for.
- Agent tools act on an account only after the chat has proved ownership with a one-time passcode.
- OTPs are random, hashed, short-lived, limited to 3 attempts and single use.
- The WhatsApp webhook checks Meta's signature and ignores replays.
- Rate limits, schema validation, allowlisted CORS and generic error messages everywhere.
- CI runs the tests, Bandit, pip-audit, npm audit and gitleaks on every push.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Configuration

Every endpoint and secret comes from the environment. See `.env.example`.

## Run the widget

```sh
cp .env.example apps/widget/.env
cd apps/widget
npm ci
npm run dev
```

To embed the built widget in a page:

```html
<script src="widget.js"></script>
<support-widget></support-widget>
```

## Database

All data is in PostgreSQL. For local work, with Docker running:

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
docker compose up -d --build postgres   # 127.0.0.1:5432
python scripts/migrate.py
```

Details, roles and the production checklist are in [docs/database.md](docs/database.md).

## Run the backend

Services share `libs/common`. `scripts/package.sh` builds one self-contained
folder per service in `build/`, ready to deploy or to run locally:

```sh
scripts/package.sh
set -a; . ./.env; set +a

# realtime server
cd build/realtime && pip install -r requirements.txt && uvicorn ws_server:app --port 8080

# any HTTP function
cd build/auth-issue-token && pip install -r requirements.txt
functions-framework --target=issue_widget_token --port 8081

# the agent (needs OPENAI_API_KEY, which is billed per use)
cd build/agent && pip install -r requirements.txt
functions-framework --target=agent_chat --port 9000

# answers WhatsApp messages; not a web server
cd build/whatsapp-worker && pip install -r requirements.txt && python worker.py
```

The services need `DATABASE_URL`. Services that call each other also need keys
and allow lists: see [docs/service-auth.md](docs/service-auth.md).
Create the first staff account with `python scripts/create_staff.py you@example.com --role admin`
(it reads `DATABASE_URL` too).

## Try the agent locally

`scripts/local_agent.py` runs the agent in the terminal against the local
database, with in-process OTP services (the passcode is printed instead of sent).
Set up the database first, as above:

```sh
python scripts/local_agent.py                 # scripted model: no key, no cost
OPENAI_API_KEY=... python scripts/local_agent.py --llm   # the real model
```

To use the widget against it, `scripts/local_backend.py` serves issue-token,
refresh-token, send-message and text-to-speech on port 8081, and the realtime
and speech-to-text sockets on 8080, with the same setup:

```sh
python scripts/local_backend.py               # add --llm for the real model
# in another terminal
cd apps/widget && npm ci && npm run dev       # needs VITE_API_BASE and VITE_WS_BASE (see .env.example)
```

Both local scripts read the model, voice and WhatsApp keys from `.env`
(`OPENAI_API_KEY`, `DEEPGRAM_API_KEY`, `WHATSAPP_*`); values still saying
`change-me` count as unset. The backend allows the origin
`http://localhost:5173`. If Vite picks another port, start the backend with
`ALLOWED_ORIGINS=http://localhost:<port>`.

### Voice (Deepgram)

The widget gets a microphone button and a read-aloud button on each reply when
built with `VITE_VOICE=on`. Spoken words go into the message box for the
customer to check before sending. Audio goes through the backend, so the
Deepgram key never reaches the browser. Without `DEEPGRAM_API_KEY` both speech
services answer "voice is not available" and the rest of the chat is unaffected.
To turn it on: set `DEEPGRAM_API_KEY` in `.env`, `VITE_VOICE=on` in
`apps/widget/.env`, and restart both.

### WhatsApp

`python scripts/local_backend.py --llm --whatsapp` also serves Meta's webhook at
`http://localhost:8081/whatsapp` and runs the WhatsApp worker. It needs the
`WHATSAPP_*` settings from a Meta app, and Meta must reach the webhook over
public HTTPS, so put a tunnel or a reverse proxy with a certificate in front of
port 8081 and register `https://<that host>/whatsapp` with
`WHATSAPP_VERIFY_TOKEN` in the Meta app. In production run `whatsapp/receive`
and `apps/whatsapp-worker` as described in [docs/database.md](docs/database.md).

## Tests

The tests run against a real PostgreSQL: a separate `neoji_test` database that
they empty between tests. The model is scripted, so they need no API key.

```sh
pip install -r requirements-dev.txt
docker compose up -d --build postgres
pytest
```

## Roadmap

- Human approval for write actions
- Tracing, cost tracking and an evaluation suite

## License

MIT
