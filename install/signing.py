"""The key that signs updates. Installed copies start a downloaded update only with a signature of this key (updates.py).

    .venv/bin/python install/signing.py        makes the key, once, and shows the public half for PUBLIC_KEY in updates.py

The key lives in the Keychain of the Mac that makes the releases (item "Jarvis update signing"), never in the project and
never on GitHub. Keep a copy in a password manager: Keychain Access, search for that name, "Show password". Whoever has
the key can make updates that every Jarvis installs. If it is lost, the next version has to be installed by hand.
"""

from __future__ import annotations

import base64

import keyring
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SERVICE, USER = "Jarvis update signing", "key"


def load() -> Ed25519PrivateKey | None:
    text = keyring.get_password(SERVICE, USER)
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(text, validate=True)) if text else None


def public(key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes_raw()).decode()


def sign(key: Ed25519PrivateKey, message: bytes) -> str:
    return base64.b64encode(key.sign(message)).decode()


if __name__ == "__main__":
    if not (key := load()):  # never replaced: installed copies know the public half of the one that is there
        key = Ed25519PrivateKey.generate()
        keyring.set_password(SERVICE, USER, base64.b64encode(key.private_bytes_raw()).decode())
        if public(load()) != public(key):
            raise SystemExit("The Keychain did not keep the key.")
    print("PUBLIC_KEY =", repr(public(key)))
