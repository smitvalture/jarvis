# Native Mac App Implementation Plan

**Goal:** A SwiftUI Mac app and an uncluttered Windows window on the existing Jarvis core.

**Architecture:** `mac/` is a Swift package with one executable. It launches the Python core, speaks WebSocket protocol v1
and keeps state in one observable store. The Windows window stays React in pywebview.

**Tech Stack:** Swift 6 tools, SwiftUI, Swift Charts, MapKit, Carbon hotkeys; Python 3.12; React 19.

**Spec:** docs/superpowers/specs/2026-12-25-native-mac-app-design.md

## Global Constraints
- macOS 14 or newer. No third-party Swift packages.
- Protocol v1 stays compatible: `tool.start` gains `panel`, nothing else changes. Nothing for the Mac may change what Windows does.
- Tier 3 approvals: button click only, no keyboard shortcut.
- Bundle id `local.jarvis.mac`, so permissions given to an older Jarvis.app are left alone.

## Review Focus
- The core fails to start: the app says so and offers Restart.
- Port 47821 is taken by an older Jarvis: the app uses a free port.
- The connection drops mid-answer: it reconnects and is not stuck on "Working".
- An approval arrives with the window closed: it is noticed (menu bar icon, notification).
- A server message lacks a field: the app shows a dash and does not crash.

## Tasks
- [x] 1. Core: `telemetry._disks()`; queue broadcasts until `ready` is sent; `--exit-with-parent`. Tests in `tests/test_core.py`.
- [x] 2. `mac/`: `JSON`, `Store.apply(_:)`, `CoreProcess`, `Socket`. Tests in `mac/Tests`.
- [x] 3. App, menu bar, hotkeys, notifications, chat, approvals.
- [x] 4. Settings.
- [x] 5. Desk, Weather, Runs, Audit, Repair.
- [x] 6. `install/make-start.py`: build and sign the native app; keep the old launcher when Swift is missing. Guides.
- [x] 7. `ui/`: remove the panels around the globe; show only steps and cards of the current request.
- [ ] 8. Full Python and UI tests, Windows-only code paths reviewed, app driven by hand against `docs/START.md`.
