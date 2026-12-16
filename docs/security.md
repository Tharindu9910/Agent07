# Security design

How the system decides who may do what, and what infrastructure must provide.
The caller and secret tables are written to be turned into deployment configuration.

## Callers and credentials

| Caller | Credential | Checked by |
| --- | --- | --- |
| Website visitor (widget) | HS256 token, `aud=widget`, signed with `JWT_SECRET`, bound to the page origin, 10-minute life, 24-hour session | `auth.require_widget` |
| Staff (agent or admin) | HS512 token, `aud=staff`, signed with `STAFF_JWT_SECRET`, carries `role`, 30-minute life | `auth.require_staff` |
| Another service | EdDSA token for the receiver's URL, signed with the caller's own key, 60-second life, caller listed in `ALLOWED_CALLERS` | `auth.require_service` |
| Meta (WhatsApp webhook) | `X-Hub-Signature-256` HMAC with `WHATSAPP_APP_SECRET` | `whatsapp/receive` |

Each check pins the algorithm, audience, issuer and token type, so one kind of
token can never be used as another. Each calling service has its own key pair
(see [service-auth.md](service-auth.md)): receivers hold only public keys, so
nothing stored on a receiver can create a token.

## Endpoint matrix

| Endpoint | Public? | Who may call | Rate limits |
| --- | --- | --- | --- |
| auth/issue-token | yes | any page on an allowed origin | 30 per IP per hour |
| auth/refresh-token | yes | widget token (up to 10 minutes after expiry) | 20 per session per hour |
| auth/staff-login | yes | anyone with staff credentials; 5 failures lock for 15 minutes | 20 per IP, 10 per email, per 15 minutes |
| messaging/send-message | yes | widget | 20 per session and 60 per IP, per minute |
| speech/text-to-speech | yes | widget | 20 per session per minute |
| speech/speech-to-text (WebSocket) | yes | widget | 10 sessions per hour, 5 minutes and 10 MB each |
| agent | **no** | send-message and whatsapp-worker services | 6 model calls per message; one message at a time per conversation |
| customers/read, add, edit | yes | agent, admin | none |
| customers/delete, admin-read, admin-edit | yes | admin | none |
| otp/send | yes | agent, admin, agent service | 3 per phone per hour; 5 per chat session or 60 per staff member per hour |
| otp/validate | yes | agent, admin, agent service | 3 attempts per code |
| otp/send-sms | **no** | otp-send service | via otp/send |
| whatsapp/receive | yes | Meta (signed) | Meta's own |
| whatsapp/send | yes | agent, admin | 60 per staff member per minute |
| realtime `/ws` | yes | widget (token in first message) | 5 sockets per session |
| realtime `/push-message` | yes* | send-message service | none |

\* The realtime server must accept browser WebSockets, so it is public, and
`/push-message` checks the service token itself.

`apps/whatsapp-worker` is not in the table: it has no endpoint. It takes jobs
from the database and calls the agent as `whatsapp-worker`.

## Agent guardrails

Agent tools (`services/agent/tools.py`) enforce these rules in code, so a
manipulated model cannot get past them:

1. Reading or changing an account needs a row in `verified_sessions` for the chat,
   which only `otp/validate` writes after a correct passcode, for the phone
   number on that account. It expires after 15 minutes.
2. The session ID comes from the agent loop, not from the model. No tool schema
   has a `session_id`, and a call that supplies one is refused.
3. The agent can block a card or report it lost, but cannot reactivate it.
4. Only name, email and address can be changed. Phone number, card number and
   status cannot be changed by the agent.
5. Identifiers are masked before the model sees them, and every call is logged
   to `audit_log`.
6. One customer message gets at most 6 model calls and about 45 seconds, and a
   conversation answers one message at a time.
7. The model is told that tool results are data, not instructions. Treat that as
   a hint only; rules 1 to 6 are what protect accounts.

The `agent` service must **not** be allowed to call the customer
endpoints directly, or it could skip these checks.

## OTP

Six digits from `secrets`, stored only as an HMAC (keyed with `OTP_HASH_KEY`),
under a hashed row ID. A code expires after 2 minutes, allows 3 attempts
and is deleted once used. Each guess locks the row while it is counted, so parallel
guesses cannot get more than 3 tries and a code works only once.

## Database

PostgreSQL, described in [database.md](database.md). Services connect as
`neoji_app`, which cannot change the schema, can only append to `audit_log` and
cannot read or alter `customer_history`. Every query passes values as bind
parameters. Statement, lock and idle-transaction timeouts limit what one bad
request can hold up. `scripts/db_maintenance.py` deletes expired rows.

All services share one database role, so a compromised service can read every
table that role can. Separate roles per service would narrow that.

## Secrets

Keep each one in a secret store and inject it as an environment variable.
Give each service only the secrets it needs.

| Secret | Used by | Notes |
| --- | --- | --- |
| `JWT_SECRET` | issue-token, refresh-token, send-message, text-to-speech, realtime, speech-to-text | at least 32 random bytes |
| `STAFF_JWT_SECRET` | staff-login, customers/*, otp/send, otp/validate, whatsapp/send | at least 64 random bytes |
| `OTP_HASH_KEY` | otp/send, otp/validate | at least 32 random bytes |
| `SERVICE_SIGNING_KEY` | send-message, agent, otp/send, whatsapp-worker | a different key for each |
| `DATABASE_URL` | every service that reads or writes data, including rate limits | the `neoji_app` password; `sslmode=verify-full` off the host |
| `MIGRATIONS_DATABASE_URL` | the migration and maintenance jobs only | the schema owner's password |
| `OTP_USER`, `OTP_PASSWORD` | otp/send-sms | SMS provider |
| `WHATSAPP_ACCESS_TOKEN` | whatsapp/receive, whatsapp/send, whatsapp-worker | |
| `WHATSAPP_APP_SECRET` | whatsapp/receive | Meta app secret |
| `WHATSAPP_VERIFY_TOKEN` | whatsapp/receive | webhook handshake |
| `DEEPGRAM_API_KEY` | speech/* | |
| `OPENAI_API_KEY` | agent | OpenAI API, when `AGENT_PROVIDER=openai` (the default) |
| `ANTHROPIC_API_KEY` | agent | Claude API, when `AGENT_PROVIDER=anthropic` |

Generate them with `openssl rand -base64 48` (or 64 bytes for `STAFF_JWT_SECRET`).

## Service identities

Each calling service signs with its own key and names itself in `SERVICE_NAME`.
Set `SERVICE_AUDIENCE` on each receiver to its own base URL (`https://host`, no
path); `outbound.call_service` mints tokens for the target's base URL, so the
two values match. A receiver needs the public keys of its callers only.

| Receiver | `ALLOWED_CALLERS` | Network |
| --- | --- | --- |
| agent | `send-message,whatsapp-worker` | private |
| realtime `/push-message` | `send-message` | public (WebSockets); app checks the token |
| otp/send, otp/validate | `agent` | public (staff use it) |
| otp/send-sms | `otp-send` | private |

A private service is reachable only from the other services. The token check
stays on even there, so network access alone is not enough to call it.

## Deployment checklist

- `ALLOWED_ORIGINS`: the exact sites that embed the widget, plus the staff console. Never `*`.
- Run the realtime server as a single instance until connections move to a shared pub/sub.
- Put a reverse proxy or API gateway in front of every public endpoint. It must
  terminate TLS and append the client address to `X-Forwarded-For`: the per-IP
  limits trust that entry, and without a proxy a client can forge it.
- Set `TRUSTED_PROXY_HOPS=1` if a load balancer sits in front of that proxy.
- Use TLS between services. A service token is a bearer credential.
- Run `apps/whatsapp-worker` if the WhatsApp channel is on.
- Run `scripts/migrate.py` before the services, and `scripts/db_maintenance.py` on a schedule.
- Work through "Before production" in [database.md](database.md).
- Create the first admin with `scripts/create_staff.py`.

## Known limits

- Staff tokens cannot be revoked before they expire (30 minutes). Disabling an account stops new sign-ins.
- Staff sign-in has no second factor yet.
- A captured service token can be replayed against its one receiver until it
  expires (60 seconds). TLS is what prevents the capture.
- A WhatsApp reply can be sent twice if a worker dies just after sending it, and
  a retried message is run through the agent again.
- Refreshing a widget token does not revoke the old one. It stays valid until it expires (at most 10 minutes).
- The agent keeps each chat for up to 48 hours, including anything the customer
  typed, such as a phone number or a passcode. Chat text is also sent to the
  model provider.
- The agent has no cost ceiling of its own; the limits are the per-message
  caps and the callers' rate limits.
- Rate-limit counters cost one database write per request.
- `customer_history` keeps earlier personal data with no retention limit yet.
- Customer columns are not encrypted inside the database.
