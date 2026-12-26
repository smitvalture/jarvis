> **Our own copy.** Start here: [docs/START.md](docs/START.md). Where it comes from: [NOTICE.md](NOTICE.md).

<p align="center">
  <img src="assets/logo.svg" alt="JARVIS Logo" width="160"/>
</p>

<h1 align="center">J.A.R.V.I.S.</h1>
<p align="center">
  <b>Personal AI Desktop Assistant for Windows, macOS and Android</b><br/>
  335 tools. Many providers for every service, India-first. Voice control. One HUD.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.12-blue" alt="Python 3.12"/>
  <img src="https://img.shields.io/badge/react-19-61DAFB" alt="React 19"/>
  <img src="https://img.shields.io/badge/kotlin-jetpack_compose-7F52FF" alt="Kotlin"/>
  <img src="https://img.shields.io/badge/tools-335-green" alt="335 Tools"/>
  <img src="https://img.shields.io/badge/license-MIT-yellow" alt="MIT License"/>
</p>

---

JARVIS is a full-stack personal AI assistant that runs entirely on your own machine: Windows 10/11 and Apple Silicon Macs. It routes requests to local or cloud LLMs, acts on your computer through 335 audited tools across 84 modules, and presents everything around a glowing globe you can control by voice or keyboard. Each request sends the model only the tools it is likely to need, and simple commands skip the model altogether, so replies start quickly. New installs start with a guided onboarding wizard, and the assistant name, wake word, and branding are fully configurable.

Say it, see it happen, stay in control.

![Jarvis on a Mac](screenshots/mac-chat.webp)

## Screenshots

Taken from version 1.8.9 with made-up sample data.

| It asks before it does something you could regret | The Desk: your day on one page |
|---|---|
| ![A card asks whether an email may be sent](screenshots/mac-ask.webp) | ![To-dos, messages and events](screenshots/mac-desk.webp) |

| Weather | The AI on your computer, with a recommendation |
|---|---|
| ![Weather today and for seven days](screenshots/mac-weather.webp) | ![Settings, Models](screenshots/mac-models.webp) |

| On Windows | Settings on Windows |
|---|---|
| ![The Windows window](screenshots/windows-console.webp) | ![Settings, Models, on Windows](screenshots/windows-models.webp) |

## Key Features

### First-Run Onboarding

The first start asks for a name, who answers (the AI on this computer or your Claude plan) and, for the AI on this computer, which model: one is recommended for your memory and graphics card, and Jarvis downloads it. On a Mac this is one page; on Windows it is a short series of steps, with a key for a cloud provider and a theme too. Everything is stored on your computer.

### Configurable Assistant Name

Rename the assistant to anything you want from Settings or during onboarding. The name propagates everywhere: title bar, taskbar, wake word, console messages, voice prompts, and the LLM system prompt. Every computer has its own name, so two of them in one room can be called apart: a custom name replaces "Hey Jarvis" on that computer, and calling one ends the conversation of the other. See [docs/START.md](docs/START.md).

### The Desk

A second screen beside the Console (Ctrl+6) that shows your day, built only from real sources. A card whose
source is not connected says so instead of showing made-up numbers.

- **Two tabs on Windows**: Today and More. The Mac shows only sections that hold something; the others are in the … menu. Any card expands to full width; saying "show me my health data" (or to-do list, messages, news, traffic, weather, calendar) opens that card without a model call
- **Briefing**: "good morning" or "brief me" gives a spoken summary of weather and air quality, to-dos, the next day and a half, unread messages and headlines, with no model call
- **Ask box**: ask anything from the Desk
- **At a glance**: what needs you first (overdue to-dos, urgent and unread messages), sleep, events today, the day's temperature and rain curve, unread ring, 7-day recovery
- **To do**: due dates the way you say them ("tomorrow 9am", "friday", "in 2 hours"), open / past due / due today counts, a Done list. Jarvis adds its own items when the weather or an urgent message calls for one, each labelled with where it was noticed (turn this off with the `desk.auto_todos` setting)
- **Coming up**: reminders, schedules, timed to-dos and events from your calendars
- **Messages**: one inbox across channels, unread and urgent first
- **Situation**: followed news feeds with severity rating, stories by hour, how fresh they are, what keeps coming up, and alert rules that notify you when keywords turn up
- **Health**: sleep score, time slept and efficiency, deep and REM, resting heart rate, HRV, VO2 max, recovery, steps, a 7-night sleep chart and trend lines. Figures Jarvis works out itself are marked "est."
- **Traffic**: how much slower than free flow, incidents, closures, the slowest road, road-by-road bars and a live map with incidents drawn on it
- **Voice memos**: record from the microphone, transcribed on this computer, searchable
- **Connections**: every wearable, map, weather, news, call and message provider with its key name and what it still needs
- **Your own cards**: Jarvis can add number, chart, gauge and list cards to any tab and keep them updated

### Weather and air quality

- Current conditions with feels-like, dew point, pressure, cloud, visibility, wind and gusts, UV; a whole-day temperature and rain chart with sunrise, sunset and a "now" line; 24-hour charts; 7 days
- Air quality on three scales side by side: India's National AQI (the headline figure in India), US EPA and European, with PM2.5, PM10, NO₂, O₃, SO₂ and CO and the main pollutant
- Says whether the reading is a measured station or a model for the area; official alerts where a provider has them; plain-language advisories (air, UV, heat, rain, wind, storms)
- Uses your location (set it in Settings if IP detection is wrong) or any city

### Wake word, even after Jarvis is closed (Windows)

- Say the assistant's name to bring Jarvis forward and speak a request
- Closing the window keeps Jarvis in the notification area
- **After a full quit**, a small listener with its own notification-area icon keeps listening, starts Jarvis when it hears the name and hands over what you said. The microphone stays on while it runs and it uses about 460 MB of memory; turn it off under Settings → Background

### Phone

- **Telegram bot**: `/brief`, `/weather`, `/todo`, `/done`, `/inbox`, `/next`, or any request in plain words
- **Web app on your Wi-Fi** (off by default): pair a phone with an 8-digit code shown on the computer, then open a small Desk in the phone's browser to read your day, tick to-dos and ask Jarvis. Approvals always stay on the computer. The connection is plain HTTP, so use it only on a network you trust
- **Health push**: an automation app on the phone can post Health Connect data (Galaxy Watch, Pixel Watch and other Wear OS and Health Connect watches) using a token that can only add health readings
- **Android companion app** (see below)

### The Core as an avatar

Jarvis can change the Core's mood, colours, particle count and speed, and morph it between the sphere and a
standing figure of light that waves, points, presents, nods or types.

### AI and Language Models
- **Your own Claude plan**, if you choose it, through the Claude Code program you installed and signed in to yourself. Off until chosen, and the local model steps in when it can't answer
- **8 LLM providers** out of the box: LM Studio, Ollama, NVIDIA NIM, Anthropic, OpenAI, Google Gemini, OpenRouter, and Groq
- **Runtime model discovery** from each provider's model list, nothing hardcoded
- **Automatic routing** with ordered preference lists and health-based fallback
- **Privacy modes**: Local Only (all cloud blocked), Hybrid, or Cloud
- **Model Ladder**: auto-escalation across 4 tiers (fast local, fast cloud, smart, premium) based on task complexity
- **Model choice by use**: every tool-capable model is ranked for acting, short commands, code, analysis, images and long documents from a live tool-call test, its speed and how recent it is; "Best" routing picks across all connected providers
- **Switch by voice**: "switch to the fastest model", "use the Claude Opus model", "which model are you using", "check for new models", "go back to automatic"
- **Streaming responses** with token-by-token output and model attribution
- **A word in between**: say or type more while it works ("put it on the right instead") and it takes that into account before its next step

### Computer Control (335 tools across 84 modules)

**Desktop and Windows**
- Search and launch installed applications
- List, focus, minimize, maximize, and close windows
- Work in any window: read its controls, click, type and press shortcuts, several steps after one question
- "Show me where": a glowing ring and a short note on the screen, and you do the click yourself
- You stay in charge: it waits while you use the mouse or keyboard, stops when another window comes up, and Esc twice ends it
- Always asks before a Send, Delete or Pay button and before Enter in a chat, in Trusted mode too
- Lock, sleep, restart, shut down (with 30s cancellation window)

**Files and Documents**
- List, search, read, write, move, copy, and delete files
- Create directories with nested paths
- Extract text from PDF, DOCX, XLSX, CSV, PPTX, JSON, ZIP
- Convert between formats (text to PDF, DOCX to TXT, XLSX to CSV)
- Open files with their default application

**Web and Browser**
- Built-in browser powered by Playwright (Edge/Chrome)
- Open pages, snapshot content, read text, click elements, fill forms
- Tab management, navigation (back/forward/reload)
- Chrome DevTools integration: list tabs, navigate, screenshot, run JS, click, type
- Open URLs in the default browser

**Communication**
- Email: list, read, and send via IMAP/SMTP (Gmail, Outlook, Yahoo, iCloud presets)
- Phone calls via Windows Phone Link
- Voice calls with a spoken message and key-press approval through Twilio, Plivo, Exotel, Vonage, Telnyx or Sinch
- Telegram bot integration for remote messaging
- Unified inbox across email, Telegram, Slack, Discord, Teams, Matrix, Mattermost, Rocket.Chat and Zulip
- Calendars through private iCal addresses (Google, Outlook, iCloud, Samsung and others)
- Buffer integration for social media posting, scheduling, and analytics

**Voice and Speech**
- Global hotkey (Ctrl+Alt+J) summons and focuses the command bar
- Windows: closing the window keeps JARVIS running in the notification area, so the wake word and hotkey still bring it back; right-click the icon to quit. Optional start at sign-in
- Wispr Flow dictation integration with auto-send after quiet period
- Text-to-speech for spoken replies (toggle on/off)
- Wake word detection ("Jarvis")
- Built-in STT fallback via faster-whisper
- NVIDIA Parakeet speech-to-text over gRPC (uses your saved NVIDIA key)
- VoiceStudio integration: fully local STT and TTS in 646 languages (install [VoiceStudio](https://github.com/debpalash/VoiceStudio) separately)
- Voice training and voiceprint recognition

**Media and Entertainment**
- System volume control (set, adjust, mute)
- Media playback control (play/pause, next, previous, stop)
- YouTube search, play, and transcript extraction
- Music search, play, and lyrics (YouTube Music + lyrics.ovh)
- Sees your screen when you ask (“what does this error mean?”): one window by itself, never Jarvis's own. It asks before a picture goes to Claude; a local model that can see looks without anything leaving the computer. Pictures are not kept
- Local image generation via Stable Diffusion WebUI (AUTOMATIC1111 / ComfyUI)

**Developer Tools**
- Git status, log, and diff inspection
- Code review copilot: git diff, blame, stats for change analysis
- Incident commander: system state capture, process detail, network audit, service status
- Error explanation with fix suggestions
- Project scaffolding (Python, Node, React, FastAPI, Flask, Next.js, HTML)
- Project analysis (language detection, dependencies, entry points)
- Shell command execution (PowerShell on Windows, zsh on macOS; with timeout and output cap)

**Smart Home**
- Home Assistant integration: list devices, control lights/switches/climate
- Get device states and trigger automations

**Weather and Travel**
- Detailed weather and air quality (see above), live traffic and commute times with and without traffic
- Flight tracking and status lookup

**Timers and Stopwatch**
- Set countdown timers with sound notification
- Stopwatch with start, stop, lap, and reset
- List and cancel active timers

**Quick Notes**
- Create, search, and manage ephemeral notes with tags
- Daily notes with structured sections (tasks, notes, events)
- Append to daily notes under specific sections

**Clipboard History and Manager**
- Automatic capture of clipboard text with secret detection (skips passwords, API keys)
- Full-text search across clipboard history via FTS5
- Source app tracking for each entry
- Clipboard manager: history browsing, pin snippets for quick recall, paste from history

**Conversation Search**
- Full-text search across all past conversations
- Filter by role (user or assistant messages)
- List and browse conversation history

**Response Customization**
- Response style presets: brief, detailed, witty, formal, casual
- Custom response instructions
- Standing instructions (persona) that persist across conversations
- Fast-path intents: common commands (mute, weather, open app, screenshot) run instantly without LLM

**Memory and Knowledge**
- Long-term memory: remember facts and preferences, recall by semantic search
- Memory review and management
- Content digests and summarization

**AI Agents and Planning**
- Create background sub-agents for parallel work
- Multi-step plan creation with user review and approval
- Agent handoff and status tracking
- Deep research pipeline with 5-stage verification
- Background task engine with SQLite checkpointing and crash recovery

**Scheduling and Routines**
- Reminders that come back, by your own clock: "remind me every day at 9 to drink water"
- Create, list, and manage scheduled tasks
- Built-in routines: morning briefing, end-of-day recap, health checks
- Condition monitors with custom prompts
- Proactive notifications (opt-in)

**Action Transparency and Dry-Run Mode**
- Action history: query the full execution log by tool name, status, or time to see what happened ("did that email send?")
- Action detail: inspect any audit entry with full arguments and error messages
- Action summary: quick status check showing success/failure/denial counts across recent operations
- Dry-run preview: see exactly what a tool would do (tier, approval needed, side effects, argument validation) without executing it
- Tool inspector: browse all available tools with their tiers, parameters, and approval requirements

**Security, Privacy, and Credentials**
- Security audit log with full action history
- Taint tracking for untrusted content
- Sensitive data redaction in logs
- Credential management via Windows Credential Manager or the macOS Keychain
- Privacy guardian: network connection audit, listening ports scan, startup programs audit, DNS lookup logger
- Credential health check: password strength analysis, HIBP Pwned Passwords k-anonymity check, secure password generator

**Geospatial Intelligence (God's Eye View)**
- 3D globe with live data: flights, ships, satellites, earthquakes, fires, weather, CCTV, traffic
- Military awareness and situation briefs
- One-command setup: clone, install, and launch via `gods_eye_setup` and `gods_eye_start`
- ~30 tools auto-registered through the MCP protocol
- Powered by [God's Eye View](https://github.com/bilawalsidhu/gods-eye-view) (MIT, CesiumJS)

**Mobile Device Control (Mobile MCP)**
- Drive iOS and Android devices: simulators, emulators, and real devices
- Screenshot, tap, swipe, type, launch/install apps, read device logs
- Screen recording, clipboard access, GPS spoofing, orientation control
- 35 tools auto-registered via MCP, works with Android SDK and Xcode

**Productivity and Focus**
- Ambient context radar: enumerate and monitor active windows, track app focus history
- Sentinel watchers: condition monitors for CPU, memory, disk, processes, files, and URLs
- Focus forge: deep work sessions with distraction tracking and session history
- Fitness companion: health reminders (hydration, posture, eye breaks), activity logging, daily summaries
- Universal scratchpad: quick notes with tags, full-text search, JSON-backed persistence
- Workflow recorder: record tool sequences as named macros, list and replay workflows

**Screenshot Organization (Clip Curator)**
- Full-screen and active-window capture with metadata
- Tag, search, and browse saved screenshots
- JSON-indexed collection at DATA_DIR/clips

**Extensibility**
- MCP (Model Context Protocol) server support
- Browse and install MCP servers from a catalogue (22 pre-configured servers)
- Configuration presets for quick setup
- Custom skills and macros

### Fast-Path Intent Matching

Simple voice commands like "mute", "open Chrome", "weather", "timer for 5 minutes", and "volume 50" skip the LLM entirely and execute instantly through pattern matching. If the fast-path fails, it falls back to the full LLM pipeline transparently.

### Heads-Up Display

The HUD is built with React 19, TypeScript, and Zustand, rendered in a pywebview/WebView2 frameless window. On a Mac, `mac/` holds a native SwiftUI app with the same look, built from Apple's own Liquid Glass controls.

- **Core Visual**: glowing particle globe that reflects agent state (idle, listening, thinking, acting, awaiting approval, error)
- **Related cards**: load, processes, network, weather, to-dos, agenda, inbox or news, only when the request was about them
- **Transcript**: the last request and its answer; the full conversation is behind the history button
- **Steps**: what Jarvis is doing right now stands under the globe; every finished step is in Audit
- **Approval Cards**: exact action details with Allow/Deny controls, keyboard operable
- **Colours**: a blue globe with gold accents, or gold with blue; Windows has more themes
- **Navigation**: Console (Chat on the Mac), Desk and Settings. Weather, Runs, Audit and Repair have shortcuts and show in the bar only while they are open or need you
- **Local model**: Settings → Models lists open models for Ollama, recommends one for this computer, and downloads, switches or deletes them. A model you already have in Ollama is used as it is, not downloaded again

### Android Companion App

A Kotlin + Jetpack Compose mobile app that connects to your JARVIS instance over Wi-Fi, Tailscale, or localhost.

- **Tile-based home screen**: weather, news feeds, quick actions and settings as native Material 3 tiles
- **LAN + Tailscale connectivity**: the app tries Tailscale IP → LAN IP → localhost, so it stays connected on mobile data via Tailscale or on the same Wi-Fi
- **News sources management**: browse and toggle the 165 curated RSS feeds from the phone
- Auto-reconnect with exponential backoff
- Send commands and receive responses
- Real-time status updates
- The APK is on the [release page of the original project](https://github.com/ankitjha67/JARVIS/releases/latest); it is not part of the releases here

### Safety Model

Every tool has a risk tier:

| Tier | Level | Behavior |
|------|-------|----------|
| T0 | Observe | Runs automatically, logged silently |
| T1 | Reversible | Runs automatically, logged visibly |
| T2 | Modify | Requires your approval before execution |
| T3 | Destructive | Requires explicit click every time |

Once untrusted content was read (a file, the clipboard, command output), every action that changes something needs approval for as long as that content is part of the conversation. Saving to long-term memory counts as such an action. JARVIS never elevates privileges, never reads credential stores, and listens on loopback only.

**Kill switch**: Ctrl+Alt+Backspace cancels every run and denies all pending approvals instantly.

### It repairs itself

A service that stops is started again. When a tool breaks, Jarvis first tries another way to do what you asked. Then it looks
for the cause in its own code with the AI on this computer, prepares a repair, and shows you the change on a card. One click on
Allow tries it on a copy, puts it in, and your request goes on. Without that click its own code never changes, and nothing the AI
wrote runs. A repair that did not help can be taken back on the Repair page. When the AI on this computer finds nothing, Jarvis asks before it sends the fault to Claude.
It waits while a game runs. Switch it off under Repair.

## Providers by category

Every outside service has several options. Keys go in **Settings → Keys** under the names shown (they are kept in
Windows Credential Manager or the macOS Keychain, never in files), and **Desk → More → Connections** shows what is
connected. Where there is a keyless option, Jarvis works before you add anything.

Status is stated plainly: **tried live** means it was called for real during development; **checked against
provider docs** means the request was written against the current documentation; **written from docs, not yet
tried** means nobody has run it with a real key or account yet. Reports from people who have those accounts are welcome.

### Language models

| Provider | Runs | Key |
|---|---|---|
| LM Studio | on this computer | none needed |
| Ollama | on this computer | none needed |
| Claude subscription | cloud | none: Claude Code, signed in with your own plan |
| NVIDIA NIM | cloud | in Settings → Models |
| Anthropic | cloud | in Settings → Models |
| OpenAI | cloud | in Settings → Models |
| Google Gemini | cloud | in Settings → Models |
| OpenRouter | cloud | in Settings → Models |
| Groq | cloud | in Settings → Models |
| A local model on another computer (LM Studio, Ollama, llama.cpp, vLLM, Jan, LocalAI, text-generation-webui, KoboldCpp) | on your own network | none needed; added under Settings → API keys. Counts as local: works in Local-only mode |
| Any OpenAI-compatible endpoint | cloud | added under Settings → API keys → Custom model endpoints |

### Maps and traffic

Order follows your country: in India, Mappls and Ola Maps are tried first.

| Provider | Gives | Key name(s) | Status |
|---|---|---|---|
| Mappls (MapmyIndia) | route, geocode, reverse | `mappls_key`, `mappls_client_id`, `mappls_client_secret` | written from docs, not yet tried |
| Ola Maps | route, map tiles, geocode | `olamaps_key` | written from docs, not yet tried |
| TomTom | incidents, flow, route, map tiles, traffic overlay, geocode, reverse | `tomtom_key` | written from docs, not yet tried |
| HERE | incidents, flow, route, map tiles, traffic overlay, geocode | `here_key` | written from docs, not yet tried |
| Google Maps | route, map tiles, traffic overlay, geocode | `google_maps_key` | written from docs, not yet tried |
| Azure Maps | incidents, flow, route, map tiles, traffic overlay, geocode | `azure_maps_key` | written from docs, not yet tried |
| Mapbox | route, map tiles, traffic overlay, geocode | `mapbox_token` | written from docs, not yet tried |
| Esri ArcGIS | incidents, route, map tiles, traffic overlay, geocode | `arcgis_key` | written from docs, not yet tried |
| MapQuest | incidents, route, geocode | `mapquest_key` | written from docs, not yet tried |
| OpenStreetMap | map tiles | none needed | tried live |

### Weather forecast

| Provider | Key name | Coverage | Status |
|---|---|---|---|
| Open-Meteo | none needed | global | tried live |
| OpenWeather | `openweathermap_key` | global | checked against provider docs |
| WeatherAPI.com | `weatherapi_key` | global | written from docs, not yet tried |
| Tomorrow.io | `tomorrow_key` | global | written from docs, not yet tried |
| Visual Crossing | `visualcrossing_key` | global | written from docs, not yet tried |
| MET Norway (yr.no) | none needed | global | tried live |
| India Meteorological Department — not available: no public API | none needed | IN | written from docs, not yet tried |

### Air quality

| Provider | Key name | Coverage | Status |
|---|---|---|---|
| WAQI (aqicn.org) | `waqi_token` | global | checked against provider docs |
| CPCB (data.gov.in) | `datagovin_key` | IN | written from docs, not yet tried |
| AirNow (US EPA) | `airnow_key` | CA, MX, US | written from docs, not yet tried |
| OpenAQ | `openaq_key` | global | written from docs, not yet tried |
| IQAir AirVisual | `iqair_key` | global | written from docs, not yet tried |
| OpenWeather air pollution | `openweathermap_key` | global | written from docs, not yet tried |
| Open-Meteo (CAMS model) | none needed | global | tried live |

### Official weather alerts

| Provider | Key name | Coverage | Status |
|---|---|---|---|
| US National Weather Service | none needed | US | tried live |
| MeteoAlarm (Europe) — not available: no public API | none needed | AL, AT, BA, BE, BG, CH, CY, CZ, DE, DK, EE, ES, FI, FR, GB, GR, HR, HU, IE, IS, IT, LI, LT, LU, LV, MD, ME, MK, MT, NL, NO, PL, PT, RO, RS, SE, SI, SK, UA | written from docs, not yet tried |

### Wearables and health

| Source | Route | Key name | Status |
|---|---|---|---|
| Oura Ring | account sync | `oura_token` | checked against provider docs |
| Fitbit / Pixel Watch | account sync | `fitbit_token` | checked against provider docs |
| Whoop | account sync | `whoop_token` | written from docs, not yet tried |
| Withings | account sync | `withings_token` | written from docs, not yet tried |
| Ultrahuman Ring | account sync | `ultrahuman_token` | written from docs, not yet tried |
| Polar | account sync | `polar_token` | written from docs, not yet tried |
| Strava | account sync | `strava_token` | written from docs, not yet tried |
| Google Fit | account sync | `googlefit_token` | written from docs, not yet tried |
| Phone push (Galaxy Watch, Pixel Watch, Wear OS via Health Connect) | phone push (Health Connect) | none needed | built; not tried with a real device |
| Samsung Galaxy Watch | phone push (Health Connect) | none needed | built; not tried with a real device |
| Noise, boAt, Fire-Boltt, Titan / Fastrack, Realme and OnePlus watches | phone push (Health Connect) | none needed | built; not tried with a real device |
| Suunto | phone push (Health Connect) | none needed | built; not tried with a real device |
| COROS | phone push (Health Connect) | none needed | built; not tried with a real device |
| File import (Samsung Health, Apple Health, Fitbit, Garmin, Google Fit, Zepp / Mi, Whoop, Strava, Oura, CSV) | export file import | none needed | built; not tried with a real device |
| Garmin | export file import | none needed | built; not tried with a real device |
| Amazfit / Zepp, Xiaomi Mi Band | export file import | none needed | built; not tried with a real device |
| Told to Jarvis | say it or type it | none needed | built; not tried with a real device |

Export formats read: Samsung Health, Apple Health, Fitbit / Google Takeout, Google Fit Takeout, Garmin Connect, Zepp Life / Mi Fitness, Whoop, Oura, Strava, and a plain CSV.

### Message channels (unified inbox)

| Channel | How messages arrive | Status |
|---|---|---|
| Email (any IMAP account) | synced every 5 minutes | tested |
| Telegram | through the connected bot | built |
| Slack | synced with a token you add | checked against provider docs |
| Discord | synced with a token you add | written from docs, not yet tried |
| Microsoft Teams | synced with a token you add | written from docs, not yet tried |
| Matrix / Element | synced with a token you add | written from docs, not yet tried |
| Mattermost | synced with a token you add | written from docs, not yet tried |
| Rocket.Chat | synced with a token you add | written from docs, not yet tried |
| Zulip | synced with a token you add | written from docs, not yet tried |
| WhatsApp | parser ready; needs a relay that can receive the service's webhook | — |
| SMS / RCS | parser ready; needs a relay that can receive the service's webhook | — |
| LINE | parser ready; needs a relay that can receive the service's webhook | — |
| Signal | parser ready; needs a relay that can receive the service's webhook | — |
| Facebook Messenger | parser ready; needs a relay that can receive the service's webhook | — |
| Instagram direct messages | parser ready; needs a relay that can receive the service's webhook | — |
| Viber | parser ready; needs a relay that can receive the service's webhook | — |
| Google Chat | no usable API yet; listed with the reason | — |
| iMessage | no usable API yet; listed with the reason | — |
| WeChat | no usable API yet; listed with the reason | — |
| KakaoTalk | no usable API yet; listed with the reason | — |
| JioChat | no usable API yet; listed with the reason | — |

### News

165 curated RSS feeds are built in (India-first: city → country → world), auto-bootstrapped on first run from the `news_sources` catalogue. Feeds are polled in parallel (up to 20 at a time) for fast refreshes. Keyed news services:

| Service | Key name | Status |
|---|---|---|
| NewsData.io | `newsdata_key` | written from docs, not yet tried |
| GNews | `gnews_key` | checked against provider docs |
| Currents | `currents_key` | checked against provider docs |
| Mediastack | `mediastack_key` | written from docs, not yet tried |
| NewsAPI.org | `newsapi_key` | checked against provider docs |
| The Guardian | `guardian_key` | written from docs, not yet tried |
| The New York Times | `nyt_key` | written from docs, not yet tried |

### Phone calls

Chosen by the country code of the number being called (+91 tries Exotel and Plivo first).

| Service | Key names | Status |
|---|---|---|
| Twilio | `twilio_sid`, `twilio_token`, `twilio_number` | checked against provider docs |
| Plivo | `plivo_auth_id`, `plivo_auth_token`, `plivo_number`, `plivo_phlo_id`, `plivo_answer_url` | written from docs, not yet tried |
| Exotel | `exotel_sid`, `exotel_key`, `exotel_token`, `exotel_number`, `exotel_app_id`, `exotel_subdomain` | written from docs, not yet tried |
| Vonage | `vonage_app_id`, `vonage_private_key`, `vonage_number` | checked against provider docs |
| Telnyx | `telnyx_key`, `telnyx_connection_id`, `telnyx_number`, `telnyx_texml_url` | written from docs, not yet tried |
| Sinch | `sinch_key`, `sinch_secret`, `sinch_number` | checked against provider docs |
| Windows Phone Link / FaceTime | none needed | fallback: dials, cannot speak a message |

### Calendars

Any calendar that offers a private iCal (ICS) address: Google Calendar, Outlook / Microsoft 365, iCloud, Samsung
Calendar, Zoho, Proton and others. Paste the address into Settings → Keys as `calendar_ics_1` … `calendar_ics_5`.
Recurring events, time zones, exceptions and cancelled events are handled. Built and unit-tested; not yet tried
against a real account.

### Speech

| Use | Options |
|---|---|
| Speech to text | faster-whisper (on this computer), NVIDIA Parakeet, VoiceStudio (local, 646 languages), Fish Audio, MiroFish, Wispr Flow dictation |
| Text to speech | A natural voice on this computer, system voices, Edge TTS, VoiceStudio, Fish Audio, MiroFish |

### Smart home, and everything else

Home Assistant covers lights, switches, climate and scenes. Any service with an MCP server can be added from the
built-in catalogue or a community list, and its tools appear alongside the built-in ones.

## Tested hardware

| Machine | What was checked |
|---|---|
| **MacBook Pro**: M5 Pro, 24 GB, macOS 27 | The Mac app in daily use: installing and updating it, answers from Ollama and from a Claude plan, voice, downloading and deleting a model, and more than 900 automated tests |
| **Windows 11 laptop** | The setup file (new, update, removal), automatic updates and answers from a Claude plan |
| **Windows 11 Home** laptop of the original project (up to 1.7.3): Intel Core i5-12500H (12 cores), 16 GB RAM, NVIDIA RTX 3050 Laptop (4 GB VRAM), 1536×864 display | 618 automated tests, the HUD driven in a browser, weather, news feeds, the base map and the after-quit wake launch against live services |
| **GitHub-hosted Windows runner** (`windows-latest`) | Automated tests, self-check, core start, and a clean install from the release bundle |
| **GitHub-hosted Mac** (`macos-15`, Apple Silicon) | Automated tests, 12 real-desktop tests, self-check, HUD launch, and a clean install from the release bundle (original project). What is still untried on a Mac: [docs/MACOS.md](docs/MACOS.md) |

Not yet tested on real hardware or accounts: any wearable (including the Galaxy Watch route), any keyed map,
weather, news or call provider, Slack / Discord / Teams and the other channel connectors, calendar feeds, the
phone web app on a real phone, and the microphone hearing the wake word while Jarvis is fully closed (the launch
and hand-over after it were verified).

Local models: only models of about 7B parameters or less are comfortable on a 4 GB GPU; cloud providers are
selected automatically when a key is present.

## Architecture

```
JARVIS
|
|-- Python 3.12 Backend (FastAPI + uvicorn)
|   |-- WebSocket Gateway (loopback only, port 47821)
|   |-- Orchestrator (agent loop, tool dispatch)
|   |-- Provider Router (8 providers, health tracking, fallback)
|   |-- Policy Engine (tier enforcement, taint tracking)
|   |-- Fast-Path Intent Matcher (instant commands)
|   |-- Tool Registry (335 tools across 84 modules, pydantic validation)
|   |-- Background Task Engine (SQLite, checkpointing)
|   |-- Deep Research Pipeline (5-stage with verification)
|   |-- Routine Engine (scheduled proactive tasks)
|   |-- Model Ladder (complexity-based auto-escalation)
|   |-- Outcome Verifier (post-action confirmation)
|   |-- Memory Store (SQLite with WAL mode)
|   |-- Scheduler (cron-like task scheduling)
|   +-- Self-Heal (automatic service recovery)
|
|-- Mac app (SwiftUI, Liquid Glass)
|
|-- React 19 HUD for Windows (TypeScript + Zustand)
|   |-- pywebview / WebView2 frameless window
|   |-- Real-time WebSocket connection
|   |-- Themes, blue with gold by default
|   +-- Responsive layout
|
+-- Android App (Kotlin + Jetpack Compose)
    |-- WebSocket client with auto-reconnect (Tailscale / LAN / localhost)
    |-- Tile-based home: weather, feeds, quick actions, settings
    |-- News sources management (165 curated feeds)
    +-- Material 3 UI
```

## Quick Start

### Easiest: install from a release

Windows: from the [public download page](https://github.com/smitvalture/jarvis-downloads/releases/latest).
Mac: from the [latest release](https://github.com/smitvalture/jarvis/releases/latest) of this private project, after signing in to GitHub.

- **Mac (Apple Silicon, macOS 14 or newer)**: open the `.dmg`, drag Jarvis onto Applications and open it there. The app is not
  signed by Apple, so allow it once under System Settings → Privacy & Security → Open Anyway.
- **Windows 10/11**: open the `-Setup.exe`. It needs no administrator rights. The file is not signed, so Windows may ask first:
  More info → Run anyway. Remove Jarvis under Settings → Apps → Installed apps.

Node.js is not needed. Python and its packages are downloaded once, which takes several minutes.
Later versions install themselves (Settings → General → Version). See [docs/START.md](docs/START.md).

To build from source instead, follow the steps below.

### 1. Install Prerequisites

| Requirement | How to get it |
|-------------|---------------|
| Windows 10/11 or macOS 14+ (Apple Silicon) | — |
| Python 3.12+ | Install **uv** (the Python manager): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` on Windows, or `curl -LsSf https://astral.sh/uv/install.sh \| sh` on macOS/Linux. uv handles Python for you. |
| Node.js 18+ | [nodejs.org](https://nodejs.org/) — download the LTS installer |
| An LLM provider | **Local (free):** install [LM Studio](https://lmstudio.ai/) or [Ollama](https://ollama.com/) and load a model. **Cloud:** grab an API key from OpenAI, Anthropic, Google Gemini, OpenRouter, Groq, or NVIDIA NIM. |

### 2. Clone, Build, Run

**Windows (PowerShell)**
```powershell
git clone https://github.com/smitvalture/jarvis.git
cd jarvis
uv sync
npm --prefix ui install
npm --prefix ui run build
uv run jarvis
```

**macOS (Terminal)**
```zsh
git clone https://github.com/smitvalture/jarvis.git && cd jarvis
./setup-macos.sh
uv run jarvis
```

A window opens and asks for a name, who answers and which model. You can change all of these later in Settings.

`uv run jarvis` shows the web window on a Mac too. The native Mac app is built with `uv run python install/make-start.py`.

### 3. Using JARVIS

- **Type** a message in the command bar and press Enter.
- **Voice**: say "Hey Jarvis" (or your custom wake word), or press **Ctrl+Alt+J** to focus the command bar. In a conversation you can talk over an answer: Jarvis falls silent and listens, and goes on if it was only an "mhm".
- **Background mode**: closing the window keeps JARVIS running, in the notification area on Windows and in the menu bar on a Mac. The wake word and hotkey still bring it back. Quit from the icon there.
- **Kill switch**: **Ctrl+Alt+Backspace** cancels every running action and denies all pending approvals.

### Self-Check

```powershell
uv run jarvis --doctor
```

Checks every platform feature (key store, shell, clipboard, windows, audio, screen capture, hotkeys…) and prints a pass / warn / fail report. Include this when you report a problem.

### Troubleshooting

| Symptom | Fix |
|---------|-----|
| `uv: command not found` | Install uv first (see step 1). |
| `npm: command not found` | Install Node.js first (see step 1). |
| "All providers failed" | Open Settings → ensure your LLM is running and the model is loaded. Run `uv run jarvis --doctor` for details. |
| LM Studio connected but chat fails | Upgrade LM Studio to the latest version. If the problem persists, pin your model name in Jarvis Settings. |
| Window closed and JARVIS is gone | It is still running: look for the icon near the clock on Windows, or in the menu bar on a Mac. |
| Wake word does nothing after quitting | Check Settings → Voice (wake word on) and Settings → Background (keep listening after quit). The listener shows its own icon near the clock; `data\sentinel.log` records what the microphone picked up (numbers only, never words). |
| Weather shows the wrong city | IP-based location can be off by a city. Set `location` in Settings. |
| Jarvis says it cannot do something it should | Only likely tools are offered per request. Ask again naming the task, or set `tool_selection` to `all` in Settings. |

### Hotkeys

| Windows | macOS | Action |
|---------|-------|--------|
| Ctrl+Alt+J | Ctrl+Option+J | Summon JARVIS and focus the command bar |
| Ctrl+Alt+Backspace | Ctrl+Option+Delete | Kill switch: cancel all runs, deny pending approvals |
| Ctrl+1 … Ctrl+7 | | Console, Audit, Repair, Settings, Runs, Desk, Weather |
| | ⌘1 … ⌘6, ⌘, | Chat, Desk, Weather, Runs, Audit, Repair, Settings |

### Run Center and document review

Open **Runs** (Ctrl+5) to compare extracts. Enter the CSV or XLSX paths and one or more business-key columns.
Select **Build Excel report** to download every break after the run finishes. Optionally enter a shared numeric
column such as RWA to include the variance waterfall. Saved workflows can be revised and scheduled from Runs.
Excel input and output use openpyxl (`uv pip install openpyxl` if missing).

In the Console, ask Jarvis to compare two local numbered document revisions or trace requirements to UAT
evidence. The regulation comparison accepts Markdown, text, DOCX and text-based PDF, with an optional
`clause,control,owner,policy` CSV. The UAT workflow accepts CSV or XLSX registers with
`requirement_id,requirement` and `test_id,requirement_id,result,evidence` columns. Results are
`pass`, `fail`, `blocked`, or `not run`. Provide a prior requirements register to identify tests for revised requirements.
Ask Jarvis to create or list a case file to track deadlines, evidence references, correspondence drafts, and next actions.

## Development

```powershell
# Run tests
uv run pytest

# Lint
uv run ruff check src tests

# Build HUD (type-check + bundle)
npm --prefix ui run build

# Run HUD in dev mode
npm --prefix ui run dev

# Run HUD tests
npm --prefix ui test
```

## Android Build

```powershell
cd android
./gradlew assembleDebug
# APK at android/app/build/outputs/apk/debug/app-debug.apk
```

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.12, FastAPI, uvicorn, SQLite (WAL mode) |
| Frontend | React 19, TypeScript, Zustand, Vite |
| Desktop Shell | pywebview with WebView2 (Windows) or WKWebView (macOS) |
| Android | Kotlin, Jetpack Compose, OkHttp WebSocket |
| Browser Automation | Playwright (Edge/Chrome) |
| Speech | Wispr Flow, faster-whisper, NVIDIA Parakeet (gRPC), VoiceStudio, Fish Audio, MiroFish, pyttsx3, Edge TTS |
| Package Manager | uv (Python), npm (Node) |
| Secrets | Windows Credential Manager / macOS Keychain via keyring |
| Platform layer | `jarvis.host`: Win32 on Windows; osascript, Quartz and built-in tools on macOS |

## Project Structure

```
JARVIS/
|-- src/jarvis/           # Python backend
|   |-- gateway.py        # Hub class, WebSocket server, lifecycle
|   |-- orchestrator.py   # Agent loop, tool dispatch
|   |-- providers/        # LLM provider implementations
|   |-- tools/            # 335 tools across 84 modules
|   |-- desk.py           # The Desk snapshot and briefing
|   |-- weather_providers.py, maps.py, health.py, channels.py, news_sources.py, call_providers.py   # provider layers
|   |-- phone.py          # Paired phone web app (home network, off by default)
|   |-- sentinel.py       # Wake word after a full quit (Windows)
|   |-- host/             # Operating-system layer (Windows, macOS)
|   |-- doctor.py         # `jarvis --doctor` self-check
|   |-- policy.py         # Tier enforcement, taint tracking
|   |-- memory.py         # Long-term memory store
|   |-- scheduler.py      # Task scheduling engine
|   |-- background_tasks.py   # Background task engine
|   |-- deep_research.py  # Research pipeline
|   |-- routines.py       # Proactive routine engine
|   |-- model_ladder.py   # Auto-escalation
|   |-- outcome_verify.py # Post-action verification
|   |-- confirmation.py   # Undo stack and confirmation gate
|   +-- ...
|-- ui/                   # React HUD
|   |-- src/
|   |   |-- App.tsx       # Main application
|   |   |-- Onboarding.tsx # First start on Windows
|   |   |-- Hud.tsx       # HUD layout and core visual
|   |   |-- Console.tsx   # Console view
|   |   |-- Desk.tsx, Weather.tsx, Traffic.tsx   # Desk, weather and map views
|   |   |-- store.ts      # Zustand state management
|   |   +-- ...
|   +-- vite.config.ts
|-- android/              # Companion app
|   +-- app/src/main/java/com/jarvis/app/
|-- install/              # Installers, the Windows setup (setup.nsi) and make-release.py
|-- tests/                # Test suite (more than 900 tests)
|-- mac/                  # Native Mac app (SwiftUI)
+-- screenshots/          # Pictures for this page (sample data)
```

## Contributing

This is a personal project, but contributions are welcome. Please open an issue first to discuss what you would like to change.

## License

MIT
