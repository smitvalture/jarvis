"""Updates: looks for a newer release on GitHub, downloads and checks it, and hands it to the system's own last step.

On a Mac the app swaps itself (mac/Sources/Jarvis/Update.swift). On Windows files in use are locked, so
install/Update-Jarvis.ps1 waits until Jarvis has quit. GitHub is asked only when the user presses the button.

The project is private: GitHub answers only with a sign-in. That is the key called "github" in the settings, or else
the sign-in of GitHub's own `gh` program when it is there. It goes to api.github.com and nowhere else.
"""

from __future__ import annotations

import hashlib
import logging
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from . import __version__, secrets
from .config import ROOT

log = logging.getLogger(__name__)

REPO = "smitvalture/jarvis"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"
ENDING = "-Windows.zip" if sys.platform == "win32" else "-Mac.dmg"
BUNDLE_ID = "local.jarvis.mac"
MAX_BYTES = 1_000_000_000


class UpdateError(Exception):
    """Said to the user as it is."""


class SignInNeeded(UpdateError):
    pass


def number(version: str) -> tuple[int, ...]:
    """'v1.8.0' -> (1, 8, 0). Anything else is no version, so it is never offered."""
    parts = version.strip().removeprefix("v").split(".")
    return tuple(int(p) for p in parts) if all(p.isascii() and p.isdigit() for p in parts) else ()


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
    token = _token()
    # httpx drops the Authorization header when GitHub sends the download on to its file server.
    return httpx.Client(headers={"User-Agent": "Jarvis", "X-GitHub-Api-Version": "2022-11-28",
                                 **({"Authorization": f"Bearer {token}"} if token else {})},
                        follow_redirects=True, timeout=30)


def check(client: httpx.Client | None = None) -> dict[str, Any] | None:
    """The newer release with a file for this system, or None when this one is the newest."""
    try:
        with client or _client() as http:
            answer = http.get(API, headers={"Accept": "application/vnd.github+json"})
    except httpx.HTTPError as exc:
        raise UpdateError("GitHub could not be reached. Check the internet connection.") from exc
    if answer.status_code in (401, 403, 404):  # GitHub says "not found" about private projects
        raise SignInNeeded("GitHub shows this private project only after a sign-in.")
    if answer.status_code != 200:
        raise UpdateError(f"GitHub answered with an error ({answer.status_code}). Try again later.")
    release = answer.json()
    version = str(release.get("tag_name") or "").removeprefix("v")
    if number(version) <= number(__version__):
        return None
    asset = next((a for a in release.get("assets") or [] if str(a.get("name")).endswith(ENDING)), None)
    if not asset:
        raise UpdateError(f"Jarvis {version} is out, but it has no file for this system.")
    return {"version": version, "notes": str(release.get("body") or "")[:6000], "url": asset["url"],
            "size": int(asset.get("size") or 0), "digest": str(asset.get("digest") or "")}


def download(release: dict[str, Any], progress: Callable[[int], None] = lambda percent: None,
             client: httpx.Client | None = None) -> Path:
    """The release file in a new folder of its own, checked against the fingerprint GitHub gives for it."""
    kind, _, wanted = release["digest"].partition(":")
    if kind != "sha256" or len(wanted) != 64:
        raise UpdateError("GitHub gave no fingerprint for the file, so it cannot be checked. Use the download page.")
    if not 0 < release["size"] <= MAX_BYTES:
        raise UpdateError("The size of the update is not plausible, so it was not downloaded.")
    target = Path(tempfile.mkdtemp(prefix="Jarvis-update-")) / f"Jarvis-{release['version']}{ENDING}"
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
    """What the last step needs: the new Jarvis.app on a Mac, the unpacked folder on Windows."""
    folder = file.parent / "new"
    if sys.platform == "win32":
        with zipfile.ZipFile(file) as z:
            z.extractall(folder)
        if not (folder / "app/install/Update-Jarvis.ps1").is_file():
            raise UpdateError("The update is not complete, so nothing was changed.")
        return folder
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
    return app


def start_windows_updater(folder: Path) -> None:
    """Its window shows the progress. It waits until Jarvis has quit, replaces the files and starts Jarvis again."""
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.Popen([str(shell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",  # noqa: S603
                      str(folder / "app/install/Update-Jarvis.ps1"), "-Target", str(ROOT), "-Go"],
                     cwd=str(folder), close_fds=True, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
