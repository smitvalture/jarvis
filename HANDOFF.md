# Notes for whoever works on Jarvis next

What the code alone does not say: how the parts fit together, how a release is made, and what was tried.

Where things are: hearing (`ears.py`, voice detector in `wake.py`, echo and "stop" in `hearing.py`), the natural voice (`phonon.py`, spoken by
the core, picked in Settings), the new look on both systems (Liquid Glass on the Mac, blue globe, gold accents, colour choice in
Settings) and the logo (`assets/logo.svg`; `logo.png` and `logo.ico` are made from it).
An answer is spoken sentence by sentence while the model still writes (`speech.Talk`). Everything said for one
request belongs to one turn; `speech.stop()` ends the turn, and other lines wait for each other (`_queue_end`). On a Mac the
sound is played inside the core (`NSSound`), because `afplay` leaves almost a second of silence between two sentences.
The tone is set by "When you talk" in `LEAN_PROMPT` and the fixed lines in `fast_path.py`. In "lean" mode the list of tools
only grows within a conversation: every change of it costs a wait of about 4 seconds (`relevance.select`).

A conversation goes on without the name (`Hub.converse`, `WakeListener.listen(follow=True)`, setting `voice.converse`): the
microphone opens again after every answer until "stop" (`Hub.rest`). While Jarvis works or talks only "stop" and the name count.
The floating globe: `mac/Sources/Jarvis/FloatingGlobe.swift`, and on Windows `floating.py` with the page `/?float=1`. The Windows
window is parked beside the screens instead of hidden, because showing it again would take the keyboard focus.

Known limit: over loudspeakers no local model hears a "stop" spoken exactly while Jarvis's own voice sounds; it is caught in
the pauses (`hearing.stops_over`). The way out would be to subtract the sound being played from the microphone (echo cancelling).

A release: raise the version in `src/jarvis/__init__.py`, `pyproject.toml` and `uv.lock`, commit, run `install/make-release.py`
(needs Xcode and `brew install makensis`), and publish the four files of `dist/` with the tag `v<version>`. Then publish `-Setup.exe` and
`-Signatures.json`, and nothing else, with the same tag in the public project `smitvalture/jarvis-downloads`. Windows looks there from
1.8.5 on, without a key; the Mac, and Windows up to 1.8.4, look at the latest release of `smitvalture/jarvis`. They take the file that ends
in `-Mac.dmg` or `-Setup.exe`, with the owner's signature from `-Signatures.json` (`updates.py`). The setup file is public for good: only
what `SHIPPED` in `make-release.py` names goes in, and `PRIVATE` there lists the words that stop it. Add new project names to that list.
The Mac app stays private, because its certificate names the owner. 1.8.0 and 1.8.1 on Windows look for `-Windows.zip`; drop the zip when nobody has those any more.

Automatic updates: `Hub._update_loop` looks once a day, `data/update/waiting.json` says what waits. It is installed at the next start:
on a Mac before the first window (`Update.installWaiting`), on Windows by the setup file with `/UPDATE` (`_setup_takes_over` in
`__main__.py`). The note becomes `tried.json` before the attempt, so a bad update is tried once and never keeps Jarvis from starting.
`setup.nsi` is only the window around `Update-Jarvis.ps1 -Quiet`; if the packages cannot be installed, that puts the old files back.
A project folder with `.git` never updates itself, unless the setup file has been used in it.

The Mac app, also the download, is signed with the certificate named in `git config jarvis.sign` (from
`security find-identity -v -p codesigning`). With it macOS keeps the permissions from one version to the next; the owner's name can be
read in it. It is valid until 2027-11-29. A build without it is signed ad hoc, and then permissions are lost with the update.
It is not notarized; that needs a paid Apple Developer account and would end the "Open Anyway" step.

The Android app is made apart, with `install/make-apk.py`, and goes only into the release of `smitvalture/jarvis`. Its key is in the same
Keychain, item "Jarvis Android signing". It does not update itself. The app only shows the phone page of the computer, so it needs a new
version only when `android/` changes; a release without that carries the last APK along, or the link in the README finds none.

Updates are signed (Ed25519). The key is in the Keychain of the Mac that makes the releases, item "Jarvis update signing"
(`install/signing.py`); it is never in the project or on GitHub. `PUBLIC_KEY` in `updates.py` is its public half. The signature covers
the file name with its version and the fingerprint. It is checked before the download is offered, and on Windows again right before the
waiting file is started. A new key means that the next version has to be installed by hand on every device. The Mac app also installs a new version
only when it is signed by the same Apple team as itself (`Update.sameOwner`), so a renewed certificate is fine.

Jarvis's file tools never write, move or delete a part of Jarvis, in any mode (`policy.is_own_path`): the program, its Python, its
data, the Mac app, or a folder that holds one of them. A shell command could, but that always asks. Files can be copied out. `data/update` is closed to its file tools altogether.

Windows over SSH: a program started from an SSH session cannot follow uv's folder links (os error 448), so the updater fails there.
Start it in the user's own session, for example with a scheduled task.
Own names: `wake.called()` is the name of this computer, set by `WakeListener.apply(name=)`. With another name than Jarvis the
"hey jarvis" model is not used, only the written words count, and the name counts only when somebody is addressed.
macOS never asks an app to quit while a sheet is open; `AppDelegate.sheetOpened` switches that off for all sheets.

Tried on a real Windows 11 laptop: the setup file (new, update, removal), a failing update, the waiting update and "Restart now".
Not tried: the daily look on Windows with the real GitHub, from start to end, and two computers with different names in one room.

The pictures in `screenshots/` were taken from 1.8.9 with sample data; take them again when the look changes.
