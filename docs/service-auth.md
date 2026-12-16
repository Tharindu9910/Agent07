# How services prove who they are

Services call each other with a token they sign themselves. The code is
`libs/common/service_tokens.py`.

## Decision: one Ed25519 key pair per calling service

| Option | Why not, or why |
| --- | --- |
| One shared HMAC secret | Every holder can impersonate every other, including receivers. |
| A token server (OAuth client credentials) | A new service to run, secure and keep available, for four callers. |
| Mutual TLS only | Sound, but needs a certificate authority, and identity stops at the TLS terminator. |
| **A key pair per caller** | Receivers hold public keys only. A leak exposes one identity. Nothing extra to run. |

A token carries the caller's name, the receiver's URL as audience, a 60-second
life and a key ID. The receiver accepts only EdDSA, requires the key to belong
to the name in the token, refuses lifetimes over 5 minutes and then applies its
`ALLOWED_CALLERS` list.

## Setting up

Only services that call others need a key: `send-message`, `agent`, `otp-send`
and `whatsapp-worker`.

```sh
mkdir -p service-keys        # ignored by git
python scripts/service_keys.py generate send-message > service-keys/send-message.jwk.json
python scripts/service_keys.py generate whatsapp-worker > service-keys/whatsapp-worker.jwk.json
```

The caller gets its private key:

```sh
export SERVICE_NAME=send-message
export SERVICE_KEY_ID=send-message-YYYYMMDD     # printed by generate
export SERVICE_SIGNING_KEY="$(cat service-keys/$SERVICE_KEY_ID.key)"
```

The receiver (here the agent) gets the public keys of the services it allows:

```sh
export SERVICE_AUDIENCE=http://localhost:9000
export ALLOWED_CALLERS=send-message,whatsapp-worker
export SERVICE_PUBLIC_KEYS="$(python scripts/service_keys.py jwks service-keys/*.jwk.json)"
```

## Rotating a key

1. `generate` with a new `--kid`.
2. Add the new public key to the receivers' `SERVICE_PUBLIC_KEYS` and deploy them.
3. Give the caller the new private key and `SERVICE_KEY_ID`, and deploy it.
4. After a minute, remove the old public key from the receivers.

If a private key leaks, remove its public key from the receivers first.

## Before production

- Keep private keys in a secret store, never in an image or a repository.
- TLS between services. Mutual TLS adds a second, independent check.
- Keep host clocks synchronised; receivers allow 5 seconds of difference.
- To refuse replays within the 60-second life, a receiver would have to record
  each token's `jti`. That costs a database write per call and is not built.
