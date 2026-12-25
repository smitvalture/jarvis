"""Updates: looks for a newer release on GitHub, downloads and checks it, and hands it to the system's own last step.

On a Mac the app swaps itself (mac/Sources/Jarvis/Update.swift). On Windows it is the setup file (install/setup.nsi).
GitHub is asked when the user presses the button and, unless that is switched off, once a day (Hub._update_loop).
What the daily look finds waits in data/update and is installed the next time Jarvis starts, never while it is used.

Windows looks in a public project that holds nothing but the setup file, so it needs no key and sends none. The Mac app
stays in the private project, because its certificate names the owner. There GitHub answers only with a sign-in: the key
called "github" in the settings, or else the one of GitHub's own `gh` program. It goes to api.github.com and nowhere else.

GitHub only delivers. What counts is the owner's signature over the file's name and fingerprint (install/signing.py): the
name holds the version, so an older file cannot be passed off as a new one either.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from . import __version__, secrets
from .config import DATA_DIR, ROOT

log = logging.getLogger(__name__)

PUBLIC = sys.platform == "win32"
REPO = "smitvalture/jarvis-downloads" if PUBLIC else "smitvalture/jarvis"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"
ENDING = "-Setup.exe" if sys.platform == "win32" else "-Mac.dmg"
SIGNATURES = "-Signatures.json"  # {file name: signature}, made by install/make-release.py
PUBLIC_KEY = "PO/zPR4gWvLUUf3xIdg1oDE0mbawjEOuql1QoDvimGw="
BUNDLE_ID = "local.jarvis.mac"
MAX_BYTES = 1_000_000_000
FOLDER = DATA_DIR / "update"  # one download at a time
SETUP_MUTEX = "JarvisSetup"  # install/setup.nsi holds it while it replaces files
NOTE = "waiting.json"  # written last; mac/Sources/Jarvis/Update.swift reads it too
TRIED = "tried.json"


class UpdateError(Exception):
    """Said to the user as it is."""


class SignInNeeded(UpdateError):
    pass


def number(version: str) -> tuple[int, ...]:
    """'v1.8.0' -> (1, 8, 0). Anything else is no version, so it is never offered."""
    parts = version.strip().removeprefix("v").split(".")
    return tuple(int(p) for p in parts) if all(p.isascii() and p.isdigit() for p in parts) else ()


def message(name: str, fingerprint: str) -> bytes:
    """What the owner signs for one file of a release."""
    return f"Jarvis update\n{name}\n{fingerprint.lower()}\n".encode()


def signed(version: str, fingerprint: str, signature: Any) -> bool:
    """Whether the owner of Jarvis released exactly this file as this version for this system."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY))
        try:
            key.verify(base64.b64decode(signature, validate=True), message(f"Jarvis-{version}{ENDING}", fingerprint))
            return True
        except (InvalidSignature, ValueError, TypeError):
            return False
    except ImportError:  # this is also asked while Jarvis starts, which must not fail over it
        log.exception("signatures cannot be checked")
        return False


def automatic() -> bool:
    """A project folder with git is never changed without a click, unless the setup file has been used there."""
    return not (ROOT / ".git").exists() or (ROOT / "Uninstall Jarvis.exe").is_file()


def waiting(note: str = NOTE) -> dict[str, Any] | None:
    """The update that is installed at the next start: version, notes, size and file."""
    try:
        found = json.loads((FOLDER / note).read_text("utf-8"))
        # The name is ours, not the note's: whoever could write the note must not choose what is started.
        expected = f"Jarvis-{found['version']}{ENDING}" if sys.platform == "win32" else "new/Jarvis.app"
        newer = number(found["version"]) > number(__version__)
        return found if newer and found["file"] == expected and (FOLDER / expected).exists() else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):  # also asked while Jarvis starts
        return None


def keep(release: dict[str, Any], ready: Path) -> None:
    note = {k: release[k] for k in ("version", "notes", "size", "signature")} | {"file": ready.relative_to(FOLDER).as_posix()}
    (FOLDER / NOTE).write_text(json.dumps(note), "utf-8")


def take() -> Path | None:
    """The waiting update, once: one that cannot be installed must not keep Jarvis from starting."""
    if not (found := waiting()):
        return None
    (FOLDER / NOTE).replace(FOLDER / TRIED)
    file = FOLDER / found["file"]
    # On a Mac it is an unpacked app; the Mac app itself checks who signed that one (Update.sameOwner).
    if file.is_file() and not signed(found["version"], hashlib.sha256(file.read_bytes()).hexdigest(), found.get("signature")):
        log.warning("the waiting update is not signed by the owner of Jarvis")
        return None
    return file


def failed() -> str | None:
    """The version that was tried and is still not the one that runs. It is not tried again without a click."""
    return (waiting(TRIED) or {}).get("version")


def forget() -> None:
    shutil.rmtree(FOLDER, ignore_errors=True)


def _token() -> str | None:
    if key := secrets.get_key("github"):
        return key
    gh = shutil.which("gh") or next((p for p in ("/opt/homebrew/bin/gh", "/usr/local/bin/gh") if os.path.exists(p)), None)
    if not gh:
        return None
    try:
        done = subprocess.run([gh, "auth", "token", "--hostname", "github.com"], capture_output=True, text=True,  # noqa: S603
                              timeout=10, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return secrets._remember(done.stdout.strip() or None)


def _client() -> httpx.Client:
    token = None if PUBLIC else _token()
    # httpx drops the Authorization header when GitHub sends the download on to its file server.
    return httpx.Client(headers={"User-Agent": "Jarvis", "X-GitHub-Api-Version": "2022-11-28",
                                 **({"Authorization": f"Bearer {token}"} if token else {})},
                        follow_redirects=True, timeout=30)


def check(client: httpx.Client | None = None) -> dict[str, Any] | None:
    """The newer release with a file for this system, or None when this one is the newest."""
    try:
        with client or _client() as http:
            answer = http.get(API, headers={"Accept": "application/vnd.github+json"})
            if not PUBLIC and answer.status_code in (401, 403, 404):  # GitHub says "not found" about private projects
                raise SignInNeeded("GitHub shows this private project only after a sign-in.")
            if answer.status_code != 200:
                raise UpdateError(f"GitHub answered with an error ({answer.status_code}). Try again later.")
            release = answer.json()
            version = str(release.get("tag_name") or "").removeprefix("v")
            if number(version) <= number(__version__):
                return None
            files = {str(a.get("name")): a for a in release.get("assets") or []}
            if not (asset := files.get(f"Jarvis-{version}{ENDING}")):
                raise UpdateError(f"Jarvis {version} is out, but it has no file for this system.")
            digest, signature = str(asset.get("digest") or ""), None
            listed = files.get(f"Jarvis-{version}{SIGNATURES}")
            if listed and int(listed.get("size") or 0) < 10_000:
                got = http.get(listed["url"], headers={"Accept": "application/octet-stream"})
                if got.status_code != 200:
                    raise UpdateError(f"The signature of Jarvis {version} could not be fetched ({got.status_code}). Try again later.")
                try:
                    signature = got.json()[asset["name"]]
                except (ValueError, KeyError, TypeError, RecursionError):
                    pass  # the same as none
    except httpx.HTTPError as exc:
        raise UpdateError("GitHub could not be reached. Check the internet connection.") from exc
    if not signed(version, digest.removeprefix("sha256:"), signature):
        raise UpdateError(f"Jarvis {version} is on GitHub, but it is not signed by the owner of Jarvis, so it was left alone.")
    return {"version": version, "notes": str(release.get("body") or "")[:6000], "url": asset["url"],
            "size": int(asset.get("size") or 0), "digest": digest, "signature": signature}


def download(release: dict[str, Any], progress: Callable[[int], None] = lambda percent: None,
             client: httpx.Client | None = None) -> Path:
    """The release file, alone in its folder, checked against the fingerprint GitHub gives for it."""
    kind, _, wanted = release["digest"].partition(":")
    if kind != "sha256" or len(wanted) != 64:
        raise UpdateError("GitHub gave no fingerprint for the file, so it cannot be checked. Use the download page.")
    if not 0 < release["size"] <= MAX_BYTES:
        raise UpdateError("The size of the update is not plausible, so it was not downloaded.")
    forget()
    FOLDER.mkdir(parents=True, exist_ok=True)
    target = FOLDER / f"Jarvis-{release['version']}{ENDING}"
    seen, done, last = hashlib.sha256(), 0, -1
    try:
        with (client or _client() as http,
              http.stream("GET", release["url"], headers={"Accept": "application/octet-stream"}) as answer,
              target.open("wb") as file):
            if answer.status_code != 200:
                raise UpdateError(f"The download was refused ({answer.status_code}).")
            for block in answer.iter_bytes(1 << 18):
                done += len(block)
                if done > release["size"]:
                    break
                file.write(block)
                seen.update(block)
                if (percent := done * 100 // release["size"]) != last:
                    last = percent
                    progress(percent)
    except httpx.HTTPError as exc:
        raise UpdateError("The download stopped. Check the internet connection and try again.") from exc
    if seen.hexdigest() != wanted.lower():
        target.unlink()
        raise UpdateError("The downloaded file is damaged, so it was thrown away. Try again.")
    return target


def unpack(file: Path, version: str) -> Path:
    """What the last step needs: the new Jarvis.app on a Mac, the setup file as it is on Windows."""
    if sys.platform == "win32":
        return file
    folder = file.parent / "new"
    disk, app = file.parent / "disk", folder / "Jarvis.app"
    folder.mkdir()
    disk.mkdir()

    def run(*command: str) -> None:
        subprocess.run(command, check=True, capture_output=True, timeout=300)  # noqa: S603

    try:
        run("/usr/bin/hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", str(disk), str(file))
        try:
            run("/usr/bin/ditto", str(disk / "Jarvis.app"), str(app))
        finally:
            subprocess.run(["/usr/bin/hdiutil", "detach", "-force", str(disk)], check=False, capture_output=True, timeout=60)
        run("/usr/bin/codesign", "--verify", "--deep", "--strict", str(app))
        info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    except (OSError, subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
        log.warning("the update could not be unpacked: %s %s", exc, getattr(exc, "stderr", ""))
        raise UpdateError("The update could not be unpacked, so nothing was changed.") from exc
    if (info.get("CFBundleIdentifier"), info.get("CFBundleShortVersionString")) != (BUNDLE_ID, version):
        raise UpdateError("The download is not the Jarvis that was announced, so nothing was changed.")
    file.unlink()
    return app


def start_setup(file: Path, hidden: bool = False) -> None:
    """A small window shows the progress. It waits until Jarvis has quit, updates it and starts it again."""
    # /D comes last and without quotes, also when the folder has spaces: that is how NSIS reads it.
    subprocess.Popen(f'"{file}" /UPDATE{" /HIDDEN" if hidden else ""} /D={ROOT}', cwd=tempfile.gettempdir(),  # noqa: S603
                     close_fds=True)
