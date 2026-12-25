# Jarvis: a native Mac app, and less clutter on both systems

## Why
On the Mac, Jarvis shows a Windows-style window: no title bar, its own window buttons, Ctrl shortcuts, a dark sci-fi
panel layout, nothing in the menu bar. The owner wants a real Mac app and wants Jarvis to keep running on Windows. The
look itself is wanted: the glowing globe on dark blue. What bothers is the information around it.

A first version in the plain standard Mac style was rejected ("even worse") on 25 December 2026. This text describes
what replaced it.

## Goals
- A SwiftUI app that does what the current window does, the Mac way.
- The same project runs on Windows. The Python core stays shared, with one WebSocket protocol (v1).
- The original look on both: particle globe with rings, dark navy, electric blue, thin square lines, the same typefaces.
- Only what was asked for: no vitals, load chart, event stream, clock, radar, network graph, model card or status chips.
  A request brings its steps and one matching card per kind (memory question: load card). The next request clears them.
- The globe shows what Jarvis is doing. It rests when the window is hidden, so it costs nothing in a game.
- The approval rules do not change: tier 3 needs a click, never a key or a voice.

## Not goals
- No rewrite of the core. The protocol gains one field: `tool.start` names the card that belongs to the tool (`panel`).
- No Security screen on the Mac until it shows real data (today its events are random).
- No light look on the Mac. The colour of the globe is a choice: blue with gold accents, or gold.

## Approaches
1. **SwiftUI on the Mac, web window on Windows, shared core. Chosen.** Real Mac behaviour; two front ends to maintain.
2. Restyle the web window only. Cheaper, but it still would not be a Mac app.
3. A cross-platform toolkit (Flutter, Qt). One front end, native on neither system.

SwiftUI does not exist on Windows, so "runs on both" means: everything Jarvis *does* lives in the core, and each system
gets the front end that suits it.

## The Mac app (`mac/`)
- **Window:** Apple's tabs in the window's toolbar (Chat, Desk, Weather, Runs, Audit, Repair), ⌘1 to ⌘6; each screen's buttons and search stand beside them. ⌘N new conversation,
  ⌘L message field, ⌘. stop, ⌘, Settings.
- **Chat:** globe, state, the last request with its answer, message field. Cards of the current request stand beside the globe,
  joined to it by a thin line. Approvals stand under it. Earlier conversation waits behind the history button, in an inspector.
- **Controls:** the system's own tabs, buttons, fields, menus and search; nothing drawn by hand that macOS has. Liquid Glass from macOS 26 on, the
  standard controls before. macOS gives them only to an app marked as built with that SDK, so `install/make-start.py` sets the mark and checks it.
- **Menu bar:** status, open, wake word, stop everything, quit. Closing the window leaves Jarvis running.
- **Notifications** when Jarvis is not in front: a question that waits, a finished answer. A notification can only open the
  app; it cannot approve anything.
- **Settings:** General, Models, Keys, Voice, Connections, Permissions, Tools.
- **Core:** the app starts `python -m jarvis --no-window --exit-with-parent`, reads the address and one-time token from its
  output, and stops it with SIGINT so its clean-up runs. If the app dies, the core notices and stops too.

## The Windows window (`ui/`)
The same window without the panels around the globe, with the same cards, drawn as glass in CSS. The looks stay selectable under
Settings → General. The Security screen is gone: it made its events up.

## Bugs fixed on the way
- The disk list shows every hidden macOS system volume and overflows.
- Broadcasts can reach a new client before `ready`.
