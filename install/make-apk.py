"""Makes dist/Jarvis-<version>-Android.apk from the committed code and signs it.

    .venv/bin/python install/make-apk.py        needs JDK 17 (JAVA_HOME) and the Android SDK (ANDROID_HOME)

Raise versionCode and versionName in android/app/build.gradle.kts for a new version. The key is made at the first run and lives in
the Keychain of the Mac that makes the releases (item "Jarvis Android signing"), never in the project and never on GitHub. Keep a
copy in a password manager: Keychain Access, search for that name, "Show password". A phone takes an update only with the same key;
if it is lost, the app has to be removed and installed again.
"""

from __future__ import annotations

import base64
import datetime
import os
import re
import runpy
import secrets
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import keyring
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, pkcs12

ROOT = Path(__file__).resolve().parents[1]
SERVICE, USER = "Jarvis Android signing", "key"  # the password, a colon, and the PKCS12 file in base64


def key() -> tuple[str, bytes]:
    if not (text := keyring.get_password(SERVICE, USER)):  # never replaced: phones know the one that is there
        password, private = secrets.token_urlsafe(24), ec.generate_private_key(ec.SECP256R1())
        name, now = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Jarvis")]), datetime.datetime.now(datetime.UTC)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(private.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=50 * 365)).sign(private, hashes.SHA256()))
        store = pkcs12.serialize_key_and_certificates(b"jarvis", private, cert, None, BestAvailableEncryption(password.encode()))
        text = f"{password}:{base64.b64encode(store).decode()}"
        keyring.set_password(SERVICE, USER, text)
        if keyring.get_password(SERVICE, USER) != text:
            raise SystemExit("The Keychain did not keep the key.")
        print("A new key is in the Keychain. Keep a copy of it in a password manager.")
    password, _, store = text.partition(":")
    return password, base64.b64decode(store, validate=True)


def main() -> None:
    sys.path.insert(0, str(ROOT / "src"))
    from jarvis import __version__

    if f'versionName = "{__version__}"' not in (ROOT / "android/app/build.gradle.kts").read_text("utf-8"):
        raise SystemExit(f"android/app/build.gradle.kts has another version than {__version__}.")
    tools = max((Path(os.environ["ANDROID_HOME"]) / "build-tools").glob("[0-9]*"), key=lambda p: [int(n) for n in re.findall(r"\d+", p.name)])
    out = ROOT / f"dist/Jarvis-{__version__}-Android.apk"
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        code = subprocess.run(["git", "archive", "HEAD", "android"], cwd=ROOT, capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", folder], input=code, check=True)
        subprocess.run(["bash", "./gradlew", "--no-daemon", "-q", "testReleaseUnitTest", "assembleRelease"], cwd=f"{folder}/android", check=True)
        plain, store = Path(folder) / "android/app/build/outputs/apk/release/app-release-unsigned.apk", Path(folder) / "store.p12"
        with zipfile.ZipFile(plain) as z:
            private = runpy.run_path(str(ROOT / "install/make-release.py"))["PRIVATE"]
            if found := {n: hit[0] for n in z.namelist() if (hit := private.search(z.read(n)))}:
                raise SystemExit(f"These words must not become public: {found}")
        password, data = key()
        store.touch(0o600)
        store.write_bytes(data)
        subprocess.run([tools / "apksigner", "sign", "--ks", store, "--ks-type", "PKCS12", "--ks-pass", "stdin", "--v4-signing-enabled", "false",
                        "--out", out, plain], input=password + "\n", text=True, check=True)
    subprocess.run([tools / "apksigner", "verify", "--print-certs", out], check=True)
    print("made", out, f"{out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
