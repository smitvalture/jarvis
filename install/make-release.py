"""Makes the two downloads of a release in dist/. Run it on a Mac with Apple's developer tools:

    .venv/bin/python install/make-release.py

Only files that are in git, plus the built display, go in: no settings, no conversations, no keys.
"""

from __future__ import annotations

import runpy
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEFT_OUT = ("android/", "mac/", "screenshots/", ".github/", "docs/superpowers/")
MAC_FIRST = """Drag Jarvis onto Applications, then open it there.

This app is not signed by Apple, so macOS refuses it the first time. Then: System Settings, Privacy & Security, scroll
down, "Open Anyway". That is needed only once.

It needs a Mac with Apple Silicon and macOS 14 or newer. The first start asks before it downloads Python and its packages.
For answers it also needs Ollama (ollama.com) with a model, or a key of a model provider.
"""
WINDOWS_FIRST = """1. Unpack the whole zip file: right-click it, "Extract All".
2. Double-click "Install or Update Jarvis".

Windows may say that it protected your PC, because the file is not signed: "More info", then "Run anyway".
A Jarvis that is there already is updated. Settings and conversations stay. It asks before it downloads anything.
For answers it also needs Ollama (ollama.com) with a model, or a key of a model provider.
"""


def files() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\0")
    names = [n for n in listed if n and not n.startswith(LEFT_OUT) and (ROOT / n).is_file()]
    return sorted(names + [p.relative_to(ROOT).as_posix() for p in (ROOT / "ui/dist").rglob("*") if p.is_file()])


def windows(names: list[str], out: Path) -> Path:
    def lines(data: bytes) -> bytes:
        return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")

    out.unlink(missing_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("Install or Update Jarvis.bat", lines((ROOT / "install/Setup (Windows).bat").read_bytes()))
        z.writestr("Read me first.txt", lines(WINDOWS_FIRST.encode()))
        for name in names:
            data = (ROOT / name).read_bytes()
            z.writestr(f"app/{name}", lines(data) if name.endswith((".bat", ".ps1")) else data)
    return out


def mac(names: list[str], out: Path, make_app) -> Path:
    with tempfile.TemporaryDirectory() as folder:
        make_app(Path(folder), names)
        (Path(folder) / "Applications").symlink_to("/Applications")
        (Path(folder) / "Read me first.txt").write_text(MAC_FIRST, "utf-8")
        subprocess.run(["/usr/bin/hdiutil", "create", "-quiet", "-ov", "-volname", "Jarvis", "-format", "UDZO",
                        "-srcfolder", folder, str(out)], check=True)
    return out


if __name__ == "__main__":
    start = runpy.run_path(str(ROOT / "install/make-start.py"))
    if changed := subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True).stdout:
        print("Not committed yet, but taken along where git knows the file:\n" + changed)
    shutil.rmtree(ROOT / "ui/dist", ignore_errors=True)
    subprocess.run(["npm", "--prefix", "ui", "run", "build"], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    (ROOT / "dist").mkdir(exist_ok=True)
    name = f"Jarvis-{start['version']()}"
    for made in (windows(files(), ROOT / f"dist/{name}-Windows.zip"), mac(files(), ROOT / f"dist/{name}-Mac.dmg", start["mac"])):
        print("made", made, f"{made.stat().st_size / 1e6:.1f} MB")
