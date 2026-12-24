"""Makes something to double-click: Jarvis.lnk next to this project on Windows, Jarvis.app one folder up on a Mac.

    Windows:  .venv\\Scripts\\python.exe install\\make-start.py
    Mac:      .venv/bin/python install/make-start.py
"""

from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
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
    return path


def mac() -> Path:
    """A small app around the project. macOS then asks for the microphone and the rest in the name of Jarvis."""
    app = ROOT.parent / "Jarvis.app"
    contents = app / "Contents"
    shutil.rmtree(app, ignore_errors=True)
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Resources").mkdir()
    start = contents / "MacOS/Jarvis"
    start.write_text(f'#!/bin/zsh\ncd "{ROOT}" || exit 1\nexec "{ROOT}/.venv/bin/python" -m jarvis\n', "utf-8")
    start.chmod(0o755)
    icons = ROOT / ".cache/Jarvis.iconset"
    shutil.rmtree(icons, ignore_errors=True)
    icons.mkdir(parents=True)
    from PIL import Image

    logo = Image.open(ROOT / "assets/logo.ico").convert("RGBA")
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            logo.resize((size * scale, size * scale), Image.Resampling.LANCZOS).save(icons / name)
    subprocess.run(["/usr/bin/iconutil", "-c", "icns", "-o", str(contents / "Resources/Jarvis.icns"), str(icons)], check=True)
    with (contents / "Info.plist").open("wb") as f:
        plistlib.dump({
            "CFBundleName": "Jarvis", "CFBundleDisplayName": "Jarvis", "CFBundleIdentifier": "local.jarvis.app",
            "CFBundleExecutable": "Jarvis", "CFBundleIconFile": "Jarvis", "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": "1.0", "CFBundleVersion": "1", "LSMinimumSystemVersion": "13.0",
            "NSHighResolutionCapable": True,
            "NSMicrophoneUsageDescription": "Jarvis listens for its name and for what you ask. The sound stays on this Mac.",
            "NSAppleEventsUsageDescription": "Jarvis opens, closes and controls apps for you.",
            "NSDesktopFolderUsageDescription": "Jarvis finds and sorts files when you ask for it.",
            "NSDocumentsFolderUsageDescription": "Jarvis finds and sorts files when you ask for it.",
            "NSDownloadsFolderUsageDescription": "Jarvis finds and sorts files when you ask for it.",
        }, f)
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)], check=True)
    return app


print("made", windows() if sys.platform == "win32" else mac())
