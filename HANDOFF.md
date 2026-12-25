# Jarvis Development Handoff -- Session 2026-12-09

## Session Summary

This session fixed the HUD display bug, built a Security monitoring view, translated 185 community skills from agentskills.io format, integrated MiroFish as a prediction module, and documented everything for the next LLM to continue.

### Completed

1. **HUD URL fix** -- The WebView2 was loading `http://0.0.0.0:47821/` which browsers reject. Fixed in `src/jarvis/__main__.py:81` to use `127.0.0.1` when HOST is `0.0.0.0`.

2. **Security view** -- Built `ui/src/Security.tsx` with:
   - Animated threat radar canvas (sweep line, event blips, pulse rings)
   - Shield status dashboard (blocked, scanned, connections, online status)
   - Network connection ring visualization
   - Firewall port status bar (open/closed/filtered)
   - Live security events feed with severity icons
   - Added `'security'` to View type in store.ts, nav entry in App.tsx (Shield icon, Ctrl+8), CSS in styles.css
   - Uses mock data -- ready to wire to real backend endpoint

3. **Skills translator** -- Built `tools/skill_translator.py`:
   - Parses agentskills.io SKILL.md (YAML frontmatter) and Jarvis native format
   - Translates to both Claude Code format (`~/.claude/skills/`) and Jarvis native format (`data/skills/`)
   - Cloned and translated 185 skills from NousResearch/hermes-agent
   - open-jarvis/openjarvis had 0 SKILL.md files (skills are referenced by name, not shipped)
   - VoltAgent/awesome-openclaw-skills is a curated index (links to clawhub.ai), no SKILL.md files

4. **MiroFish integration** -- Cloned to `vendor/mirofish/`, created:
   - `src/jarvis/tools/mirofish_tools.py` -- 5 tools: build_graph, simulate, status, report, chat
   - `data/skills/mirofish_prediction/SKILL.md` -- Jarvis skill with triggers and workflow
   - Config entries in `src/jarvis/config.py` (MIROFISH_DIR, MIROFISH_URL)

5. **Mobile app redesign** -- Completely revamped `android/app/src/main/java/com/jarvis/app/MainActivity.kt`:
   - Cinematic orb-based home screen inspired by Augma OSO (tonythetechie/augma.im reels)
   - Central pulsing orb with radial glow, sweep gradient border, breathing animation
   - Quick action ring (voice/chat/settings) orbiting the core
   - Ambient floating particle background (40 particles, slow upward drift)
   - Translucent status strip replacing the old solid TopAppBar
   - Glassmorphism message cards with accent-tinted borders
   - Animated agent indicator (sequential dot sweep instead of static dots)
   - Orb-to-chat transition with scale/alpha animation
   - Auto-switches to chat view when messages arrive, back to orb when empty
   - All 3 themes preserved (Ion/Holographic/Sovereign)
   - Reference reels studied: 6 from tonythetechie/augma.im showing OSO overlay, folding animations, blur transitions, orb home

### Pending (for next session)

1. **Security view** -- Removed on 2026-12-25 because its data was made up. If it comes back, with real data only. Need to:
   - Add a telemetry endpoint in gateway.py for real security events
   - Add security event protocol messages in protocol.ts/protocol.py
   - Pull real network connections, firewall status, and threat data

2. **MiroFish setup** -- Needs .env file with LLM_API_KEY and ZEP_API_KEY in `vendor/mirofish/`, Node 18+ installed, `npm run setup:all` run once

3. **News integration** -- Get all free news APIs and RSS feeds:
   - **India (separate region)**: Google News India, Yahoo News India, Times of India RSS, NDTV, The Hindu, Indian Express, Hindustan Times, Economic Times, Mint, Business Standard, IANS, PTI feeds
   - **Free APIs**: NewsAPI.org (free tier), GNews.io, Currents API, MediaStack, NewsData.io, The Guardian API, NYT API
   - **Global RSS by region**: BBC (UK/World), Reuters, AP News, Al Jazeera (Middle East), NHK (Asia), Deutsche Welle (Europe), ABC Australia, France24, TASS (Russia), Xinhua (China), Africa News
   - Divide into regions: India, South Asia, East Asia, Middle East, Europe, Americas, Africa, Oceania
   - Wire into Jarvis digest/briefing system

4. **Build and test mobile app** -- The redesigned Compose UI needs to be built on an Android device/emulator to verify animations and transitions

---

## Architecture Overview

### Tech Stack
- **Backend**: Python 3.12, FastAPI/uvicorn, SQLite, WebSocket protocol
- **Frontend**: React 18 + TypeScript + Zustand store + Canvas2D animations + Vite
- **Android**: Kotlin/Jetpack Compose, OkHttp WebSocket, multi-host fallback
- **Desktop**: pywebview (WebView2 on Windows), Win32 tray icon
- **Networking**: Tailscale for mobile data (PC: 100.71.190.127, phone: 100.81.123.58)

### Key Files

| File | Purpose |
|------|---------|
| `src/jarvis/__main__.py` | Entry point, tray icon, HUD window |
| `src/jarvis/gateway.py` | FastAPI app, WebSocket handler, static file serving |
| `src/jarvis/config.py` | All configuration constants |
| `src/jarvis/protocol.py` | Server-side wire protocol |
| `src/jarvis/skills.py` | SkillRegistry -- keyword matching, system prompt injection |
| `src/jarvis/tools/` | 70+ tool modules (each has Args model + @tool decorator) |
| `ui/src/App.tsx` | Main app, navigation, view switching |
| `ui/src/Core.tsx` | Particle sphere visualization (450 lines) |
| `ui/src/Hud.tsx` | Canvas components: Backdrop, Radar, NetWave, etc. |
| `ui/src/Security.tsx` | Security monitoring view (NEW) |
| `ui/src/store.ts` | Zustand state, View type, reduce() pure reducer |
| `ui/src/protocol.ts` | TypeScript wire protocol (30+ message types) |
| `ui/src/styles.css` | CSS tokens, 3 themes (Ion/Holographic/Sovereign) |
| `android/` | Kotlin mobile app |
| `tools/skill_translator.py` | agentskills.io to Claude Code/Jarvis translator (NEW) |

### Wire Protocol
- WebSocket on port 47821 with token auth (hash fragment)
- `ServerMessage` union type: 30+ message types (telemetry, agent state, avatar, weather, etc.)
- `ClientMessage` union type: user.message, settings.set, approval.respond, etc.
- Protocol version 1, mirrored between Python and TypeScript

### View System
```
type View = 'console' | 'desk' | 'weather' | 'security' | 'audit' | 'repair' | 'settings' | 'runs';
```

### Skill System
- Jarvis native: `data/skills/<name>/SKILL.md` with `# Name`, `Trigger:`, `Description:`, `Auto:`
- Matched by keyword substring in `SkillRegistry.match()`, injected into system prompt
- Claude Code: `~/.claude/skills/<name>/SKILL.md` with YAML frontmatter

### Themes
- **Ion** (default): blue (#38b6ff)
- **Holographic**: cyan (#00f0ff)
- **Sovereign**: gold (#f2ca50)

---

## How to Pick Up

### Dev Environment
```
# Start Jarvis (from E:\Python\Jarvis)
uv run python -m jarvis

# UI dev server (hot reload)
cd ui && npm run dev

# Build UI for production
cd ui && npm run build

# Run skills translator
python tools/skill_translator.py clone-and-translate

# Start MiroFish (requires .env setup first)
cd vendor/mirofish && npm run dev
```

### Key Commands
- HUD opens automatically on start (pywebview window)
- Tray icon: right-click for menu, double-click to show HUD
- WebSocket: `ws://127.0.0.1:47821/ws` with token auth
- Android: connects via LAN or Tailscale with multi-host fallback

---

## Key Decisions and Preferences

- **Cinematic, motion-rich HUD** -- not boxed dashboards. Canvas animations, particle effects, sweep radars
- **Auto-pick best cloud models** -- don't ask user which model, just use the best available
- **India-first, multi-provider** -- every integration category needs several providers; Indian ones primary, global ones available
- **Never write inspiration names** in code, docs, commits, branches, PRs
- **C: drive nearly full** -- keep caches/data/toolchains on E:; machine has 16 GB RAM, 4 GB VRAM
- **Security view uses mock data** -- decision to ship with realistic mock data first, wire to real backend later
- **Skills translator outputs dual format** -- both Claude Code and Jarvis native from same source

## Open work (25 December 2026)

Done: hearing (`ears.py`, voice detector in `wake.py`, echo and "stop" in `hearing.py`), the natural voice (`phonon.py`, spoken by
the core, picked in Settings), the new look on both systems (Liquid Glass on the Mac, blue globe, gold accents, colour choice in
Settings) and the logo (`assets/logo.svg`; `logo.png` and `logo.ico` are made from it).
Also done: an answer is spoken sentence by sentence while the model still writes (`speech.Talk`). Everything said for one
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

Not tried: a real microphone conversation from start to end, and all of the speaking on a real Windows PC.
Not tried at all: the floating globe on a real Windows PC (focus, taskbar, see-through, scaling, two monitors).
Not tried by hand yet: a real microphone in a real room, the new Windows window on a real Windows PC.
The pictures in `screenshots/` were taken from 1.8.9 with sample data; take them again when the look changes.
