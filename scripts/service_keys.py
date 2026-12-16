"""Make the Ed25519 keys services use to call each other (libs/common/service_tokens.py).

    python scripts/service_keys.py generate agent > agent.jwk.json
    python scripts/service_keys.py jwks agent.jwk.json send-message.jwk.json

generate writes the private key to service-keys/<kid>.key (readable by you only,
never printed) and prints the public key. jwks merges public keys into one
SERVICE_PUBLIC_KEYS value for a receiver.
"""
import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
from jwt.utils import base64url_encode

NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")


def public_jwk(service: str, kid: str, key: Ed25519PrivateKey) -> dict:
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return {"kty": "OKP", "crv": "Ed25519", "kid": kid, "svc": service, "x": base64url_encode(raw).decode()}


def generate(service: str, kid: str, directory: Path) -> dict:
    """Write a new private key and return its public JWK. Never overwrites a key."""
    if not (NAME.match(service) and NAME.match(kid)):
        raise ValueError("Use lower-case letters, digits, dot, dash or underscore")
    key = Ed25519PrivateKey.generate()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Created with 0600 from the start, so it is never readable by others, even briefly.
    handle = os.open(directory / f"{kid}.key", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "wb") as file:
        file.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    return public_jwk(service, kid, key)


def merge(paths: list[Path]) -> str:
    keys = []
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        keys.extend(data["keys"] if "keys" in data else [data])
    if len({key["kid"] for key in keys}) != len(keys):
        raise ValueError("Two keys have the same kid")
    return json.dumps({"keys": keys}, separators=(",", ":"))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("generate", help="a new key pair for one calling service")
    new.add_argument("service")
    new.add_argument("--kid", help="key ID (default: <service>-<today>)")
    new.add_argument("--out", type=Path, default=Path("service-keys"), help="directory for the private key")
    join = commands.add_parser("jwks", help="merge public keys for SERVICE_PUBLIC_KEYS")
    join.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "jwks":
            print(merge(args.files))
            return
        kid = args.kid or f"{args.service}-{date.today():%Y%m%d}"
        print(json.dumps(generate(args.service, kid, args.out)))
        print(f"Private key: {args.out / f'{kid}.key'} (set it as SERVICE_SIGNING_KEY, "
              f"with SERVICE_NAME={args.service} SERVICE_KEY_ID={kid})", file=sys.stderr)
    except FileExistsError as err:
        sys.exit(f"Refusing to overwrite {err.filename}; choose another --kid")
    except (OSError, ValueError, KeyError) as err:
        sys.exit(f"Failed: {err}")


if __name__ == "__main__":
    main()
