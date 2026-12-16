# Agentic Support Widget

An embeddable customer-support chat widget with a Python backend: web chat, WhatsApp,
OTP verification, customer records and speech services.

## Layout

| Path | Contents |
| --- | --- |
| `apps/widget` | Preact web component, built to a single `widget.js` |
| `apps/realtime` | FastAPI WebSocket server that pushes replies to the widget |
| `services/auth` | Token issue and refresh |
| `services/messaging` | Chat message handling |
| `services/customers` | Customer record functions |
| `services/otp` | One-time passcode send and verify |
| `services/whatsapp` | WhatsApp Cloud API webhook, worker and sender |
| `services/speech` | Speech-to-text and text-to-speech |
| `services/agent-tools` | Functions the agent will call as tools |

## Message flow

```
widget -> issue-token -> send-message -> agent (AGENT_URL)
   ^                          |
   +------ realtime <---------+
```

The agent service is external to this repository. Any HTTP endpoint that accepts
`{conversation_id, message}` and returns `{response}` will work.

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

```sh
# realtime server
cd apps/realtime && pip install -r requirements.txt && uvicorn ws_server:app --port 8080

# any HTTP function
cd services/auth/issue-token && pip install -r requirements.txt
functions-framework --target=issue_widget_token --port 8081
```

Google Cloud credentials with Firestore access are needed for the functions.

## Roadmap

- Tool-calling agent loop inside this repository
- Human approval for write actions
- Authentication on internal endpoints and token refresh in the widget
- Tracing, cost tracking and an evaluation suite
- Tests and CI for the services

## License

MIT
