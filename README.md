# Agentic Support Widget

An embeddable customer-support chat widget with a Python backend and its own
tool-calling agent: web chat, WhatsApp, OTP verification, customer records and
speech services.

## Layout

| Path | Contents |
| --- | --- |
| `apps/widget` | Preact web component, built to a single `widget.js` |
| `apps/realtime` | FastAPI WebSocket server that pushes replies to the widget |
| `services/auth` | Widget tokens and staff sign-in |
| `services/messaging` | Chat message handling |
| `services/customers` | Customer record functions |
| `services/otp` | One-time passcode send and verify |
| `services/whatsapp` | WhatsApp Cloud API webhook, worker and sender |
| `services/speech` | Speech-to-text and text-to-speech |
| `services/agent` | The agent: tool-calling loop, guarded tools and model providers |
| `libs/common` | Shared auth, HTTP, rate limits, OTP and outbound calls |
| `scripts` | Packaging and staff account setup |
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
it has an answer. It keeps the conversation in Firestore. See
[docs/agent.md](docs/agent.md). The model is OpenAI's gpt-6-luna by default;
Claude is also supported, and other providers plug in behind one small interface.

## Security

Every endpoint needs one of three credentials: a widget session token, a staff
token with a role, or a Google ID token from an allowed service account. Shared
secrets between services are gone. The full matrix, threat model and IAM plan
are in [docs/security.md](docs/security.md). Highlights:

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
```

Google Cloud credentials with Firestore access are needed for the functions.
The tests use a scripted model, so they need no API key and cost nothing.
Create the first staff account with `python scripts/create_staff.py you@example.com --role admin`.

## Tests

```sh
pip install -r requirements-dev.txt
pytest
```

## Roadmap

- Human approval for write actions
- Tracing, cost tracking and an evaluation suite

## License

MIT
