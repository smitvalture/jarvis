"""Makes something to double-click: Jarvis.lnk next to this project on Windows, Jarvis.app one folder up on a Mac.

    Windows:  .venv\\Scripts\\python.exe install\\make-start.py
    Mac:      .venv/bin/python install/make-start.py [folder for Jarvis.app]
"""

from __future__ import annotations

import ctypes
import plistlib
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def windows() -> Path:
    import win32com.client

    path = ROOT / "Jarvis.lnk"
    link = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(path))
    link.TargetPath = str(ROOT / ".venv/Scripts/pythonw.exe")
    link.Arguments = "-m jarvis"
    link.WorkingDirectory = str(ROOT)
    link.IconLocation = str(ROOT / "assets/logo.ico")
    link.Description = "Jarvis"
    link.Save()
    # Explorer keeps icons in memory: without a word from us the taskbar shows the logo of the version before.
    notify = ctypes.WinDLL("shell32").SHChangeNotify
    for changed in (ROOT / "assets/logo.ico", path):
        notify(0x2000, 0x1005, ctypes.c_wchar_p(str(changed)), None)  # this item was updated
    notify(0x08000000, 0x1000, None, None)  # read all icons again
    return path


OLDEST = "14.0"  # the first macOS the app runs on, as in mac/Package.swift


def native() -> Path | None:
    """The SwiftUI app in mac/, built here. None without Apple's developer tools."""
    if subprocess.run(["/usr/bin/xcrun", "--find", "swift"], check=False, capture_output=True).returncode != 0:
        return None
    # macOS draws an app the way it looked when its SDK was new: Liquid Glass needs 26 or later. Left alone, `swift build` notes the
    # oldest macOS the app runs on in place of the SDK, and every window gets the old look.
    sdk = subprocess.run(["/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-version"], check=True, capture_output=True, text=True).stdout.strip()
    note = [part for word in ("-platform_version", "macos", OLDEST, sdk) for part in ("-Xlinker", word)]
    build = ["/usr/bin/xcrun", "swift", "build", "-c", "release", "--package-path", str(ROOT / "mac"), "--product", "Jarvis", *note]
    subprocess.run(build, check=True)
    folder = subprocess.run([*build, "--show-bin-path"], check=True, capture_output=True, text=True).stdout.strip()
    program = Path(folder) / "Jarvis"
    noted = subprocess.run(["/usr/bin/xcrun", "vtool", "-show-build", str(program)], check=True, capture_output=True, text=True).stdout.split()
    if noted[noted.index("sdk") + 1] != sdk or noted[noted.index("minos") + 1] != OLDEST:
        raise SystemExit(f"The app was not marked as built with the macOS {sdk} SDK for macOS {OLDEST} and later.")
    return program


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]


def signer() -> str:
    """The certificate for the app: `git config jarvis.sign <fingerprint>`, kept in .git and never in the project.
    With it macOS knows the next build as the same app and keeps its permissions. "-" is a signature without a name."""
    found = subprocess.run(["git", "config", "jarvis.sign"], cwd=ROOT, capture_output=True, text=True, check=False)
    return found.stdout.strip() or "-"


def mac(folder: Path, carry: list[str] | None = None) -> Path:
    """Jarvis.app: the SwiftUI app, or without Apple's developer tools a small launcher for the web window.

    It uses this project folder. With `carry`, a list of files of the project, it takes those along and needs nothing else:
    that is the app to download (see make-release.py and mac/Sources/Jarvis/Setup.swift).

    macOS asks for the microphone and the rest in the name of Jarvis.
    """
    program = native()  # first, so that a failed build leaves the app that is there alone
    app = folder / "Jarvis.app"
    contents = app / "Contents"
    shutil.rmtree(app, ignore_errors=True)
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Resources").mkdir()
    start = contents / "MacOS/Jarvis"
    if program:
        shutil.copy2(program, start)
        subprocess.run(["/usr/bin/strip", "-S", "-x", str(start)], check=True)  # debug information names the folders of this Mac
        shutil.copytree(ROOT / "mac/Fonts", contents / "Resources/Fonts")
        for name in carry or []:
            (target := contents / "Resources/core" / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target)
        if carry:  # uv installs Python and the packages on the first start
            (contents / "Helpers").mkdir()
            shutil.copy2(ROOT / ".tools/uv", contents / "Helpers/uv")
            subprocess.run(["/usr/bin/codesign", "--force", "--sign", signer(), str(contents / "Helpers/uv")], check=True)
    elif carry:
        raise SystemExit("The app to download can only be built with Apple's developer tools.")
    else:
        print("Swift was not found (xcode-select --install brings it), so this app opens the web window.")
        start.write_text(f'#!/bin/zsh\ncd "{ROOT}" || exit 1\nexec "{ROOT}/.venv/bin/python" -m jarvis\n', "utf-8")
    start.chmod(0o755)
    icons = ROOT / ".cache/Jarvis.iconset"
    shutil.rmtree(icons, ignore_errors=True)
    icons.mkdir(parents=True)
    from PIL import Image

    # macOS leaves a margin around the rounded square; without it the icon looks too big beside the others.
    logo = Image.new("RGBA", (1024, 1024))
    logo.paste(Image.open(ROOT / "assets/logo.png").convert("RGBA").resize((824, 824), Image.Resampling.LANCZOS), (100, 100))
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            logo.resize((size * scale, size * scale), Image.Resampling.LANCZOS).save(icons / name)
    subprocess.run(["/usr/bin/iconutil", "-c", "icns", "-o", str(contents / "Resources/Jarvis.icns"), str(icons)], check=True)
    with (contents / "Info.plist").open("wb") as f:
        plistlib.dump({
            "CFBundleName": "Jarvis", "CFBundleDisplayName": "Jarvis", "CFBundleIdentifier": "local.jarvis.mac" if program else "local.jarvis.app",
            "CFBundleExecutable": "Jarvis", "CFBundleIconFile": "Jarvis", "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": version(), "CFBundleVersion": version(), "LSMinimumSystemVersion": OLDEST if program else "13.0",
            "NSHighResolutionCapable": True, **({} if carry else {"JarvisRoot": str(ROOT)}),
            "NSMicrophoneUsageDescription": "Jarvis listens for its name and for what you ask. The sound stays on this Mac.",
            "NSAppleEventsUsageDescription": "Jarvis opens, closes and controls apps for you.",
            "NSDesktopFolderUsageDescription": "Jarvis finds and sorts files when you ask for it.",
            "NSDocumentsFolderUsageDescription": "Jarvis finds and sorts files when you ask for it.",
            "NSDownloadsFolderUsageDescription": "Jarvis finds and sorts files when you ask for it.",
        }, f)
    # The owner's name can be read in the signature, also in the download. In return macOS keeps the permissions after an update.
    subprocess.run(["/usr/bin/codesign", "--force", "--timestamp=none", "--sign", signer(), str(app)], check=True)
    return app


if __name__ == "__main__":
    print("made", windows() if sys.platform == "win32" else mac(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT.parent))
