"""Makes the downloads of a release in dist/. Run it on a Mac with Apple's developer tools and NSIS (brew install makensis):

    .venv/bin/python install/make-release.py

It signs the updates with the key in the Keychain (install/signing.py); without it installed copies refuse them.
Only what SHIPPED names and git knows, plus the built display, goes in: no settings, conversations, keys, tests or notes.
The setup file is public (updates.py), so it also stops when a file holds one of the PRIVATE words.
The Windows zip is there for the update button of 1.8.0 and 1.8.1, which looks for it. Later versions take the setup file.
"""

from __future__ import annotations

import hashlib
import json
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = ("src/", "assets/", "docs/START.md", "install/Install-Jarvis.ps1", "install/Update-Jarvis.ps1",
           "install/Uninstall-Jarvis.ps1", "install/make-start.py", "LICENSE", "NOTICE.md", "pyproject.toml", "uv.lock")
# Came along until 1.8.4. An update leaves them where they are, so removing Jarvis still has to take them away.
EARLIER = (".gitattributes", ".gitignore", "CONTEXT.md", "FEATURE_IDEAS.md", "HANDOFF.md", "PRD.md", "README.md", "checks",
           "setup-macos.sh", "tests", "tools")
PRIVATE = re.compile(rb"(?i:beedee|practena|declutter|riddhi|\bsmit\b|valture(?!/jarvis)|\bvaltu\b|smit-rog|[\w.]@gmail\.com)"
                     rb"|/Users/\w|100\.(?:71|81|107)\.\d")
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
    names = [n for n in listed if n.startswith(SHIPPED) and (ROOT / n).is_file()]
    return sorted(names + [p.relative_to(ROOT).as_posix() for p in (ROOT / "ui/dist").rglob("*") if p.is_file()])


def nothing_private(names: list[str]) -> list[str]:
    if found := {n: hit[0].decode() for n in names if (hit := PRIVATE.search((ROOT / n).read_bytes()))}:
        raise SystemExit(f"These words must not become public: {found}")
    return names


def lines(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


def content(name: str) -> bytes:
    data = (ROOT / name).read_bytes()
    return lines(data) if name.endswith((".bat", ".ps1")) else data


def windows(names: list[str], out: Path) -> Path:
    out.unlink(missing_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("Install or Update Jarvis.bat", lines((ROOT / "install/Setup (Windows).bat").read_bytes()))
        z.writestr("Read me first.txt", lines(WINDOWS_FIRST.encode()))
        for name in names:
            z.writestr(f"app/{name}", content(name))
    return out


def pictures(folder: Path) -> None:
    """The logo in the shapes that a Windows setup shows: at the side of the first page and in the corner of the others."""
    from PIL import Image

    logo = Image.open(ROOT / "assets/logo.png").convert("RGBA")
    for name, size, side, at, back in (("side", (492, 942), 380, (56, 281), "#050b18"), ("header", (450, 171), 141, (294, 15), "white")):
        picture = Image.new("RGB", size, back)
        small = logo.resize((side, side), Image.Resampling.LANCZOS)
        picture.paste(small, at, small)
        picture.save(folder / f"{name}.bmp")
    shutil.copy2(ROOT / "assets/logo.ico", folder)


def setup(names: list[str], out: Path, version: str) -> Path:
    """The setup file for Windows. NSIS makes it on this Mac."""
    if not (nsis := shutil.which("makensis")):
        raise SystemExit("The setup file for Windows needs NSIS: brew install makensis")
    with tempfile.TemporaryDirectory() as folder:
        app, art, remove = Path(folder) / "app", Path(folder) / "art", Path(folder) / "remove.nsh"
        for name in names:
            (target := app / name).parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content(name))
        art.mkdir()
        pictures(art)
        top = sorted({name.split("/")[0] for name in names} - {"data"} | set(EARLIER))
        remove.write_text("".join(f'{"RMDir /r" if (ROOT / name).is_dir() else "Delete"} "$INSTDIR\\{name}"\n' for name in top), "utf-8")
        subprocess.run([nsis, "-V2", "-WX", "-INPUTCHARSET", "UTF8", f"-DVERSION={version}", f"-DAPP={app}", f"-DART={art}",
                        f"-DREMOVE={remove}", f"-DOUT={out}", str(ROOT / "install/setup.nsi")], check=True)
    return out


def mac(names: list[str], out: Path, make_app) -> Path:
    with tempfile.TemporaryDirectory() as folder:
        make_app(Path(folder), names)
        (Path(folder) / "Applications").symlink_to("/Applications")
        (Path(folder) / "Read me first.txt").write_text(MAC_FIRST, "utf-8")
        subprocess.run(["/usr/bin/hdiutil", "create", "-quiet", "-ov", "-volname", "Jarvis", "-format", "UDZO",
                        "-srcfolder", folder, str(out)], check=True)
    return out


def signatures(made: list[Path], out: Path) -> Path:
    import signing

    from jarvis import updates

    if not (key := signing.load()) or signing.public(key) != updates.PUBLIC_KEY:
        raise SystemExit("The key in the Keychain is not the one that updates.py knows (install/signing.py).")
    prints = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in made}
    out.write_text(json.dumps({n: signing.sign(key, updates.message(n, p)) for n, p in prints.items()}, indent=1) + "\n", "utf-8")
    return out


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    start = runpy.run_path(str(ROOT / "install/make-start.py"))
    if changed := subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True).stdout:
        print("Not committed yet, but taken along where git knows the file:\n" + changed)
    shutil.rmtree(ROOT / "ui/dist", ignore_errors=True)
    subprocess.run(["npm", "--prefix", "ui", "run", "build"], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    (ROOT / "dist").mkdir(exist_ok=True)
    name, names = f"Jarvis-{start['version']()}", nothing_private(files())
    updated = [setup(names, ROOT / f"dist/{name}-Setup.exe", start["version"]()), mac(names, ROOT / f"dist/{name}-Mac.dmg", start["mac"])]
    for made in (windows(names, ROOT / f"dist/{name}-Windows.zip"), *updated, signatures(updated, ROOT / f"dist/{name}-Signatures.json")):
        print("made", made, f"{made.stat().st_size / 1e6:.1f} MB")
