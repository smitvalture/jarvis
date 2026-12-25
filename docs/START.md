# Jarvis: start here

## Start it
- **Windows:** double-click `Jarvis` in `C:\Users\<you>\Jarvis`. Closing the window keeps it next to the clock; right-click there to quit.
- **Mac:** double-click `Jarvis` in the folder that holds the project. Closing the window keeps it in the menu bar; ⌘Q quits.

The first start takes about 15 seconds: it starts Ollama and lets the model read its instructions.

The window shows the globe, your last request and its answer, and nothing else. A card appears beside the globe when one
belongs to the request, such as the ping card for "What is my ping?". The clock button at the top right brings back the rest
of the conversation. Click the globe to talk. Settings → General changes the colour of the globe.

## Let it listen
Settings → Voice → turn on the wake word. From then on the microphone is on while Jarvis runs, and the sound stays on
this computer. Say "Hey Jarvis", then what you want. "Voice training" there takes a few minutes and helps with accents.
The same page has the voice Jarvis speaks with. The natural voices also run on this computer.

After an answer Jarvis listens again without its name, so you can simply go on. Say "stop" (or click the globe) to end it;
then it waits for "Hey Jarvis" again. It also ends after five minutes without a word. While it listens like this, it takes
everything said in the room for a request. "Keep the conversation going" on the same page switches this off.

Gold rings that follow your voice: it hears you. Blue waves going out from the globe: it speaks.

## The floating globe
While the Jarvis window is not in front, a small globe stays on top of your other windows. Drag it anywhere, click it to talk
or to stop, double-click it to open Jarvis. It goes away while a game runs. To hide it: right-click it on the Mac, or
Settings → Voice on Windows.

On a Mac, System Settings → Privacy & Security also has to allow Jarvis: Microphone (to hear), Accessibility (to close
windows and type), Screen Recording (only to look at the screen). macOS may ask for these again after the app was rebuilt.

## Things to say
| | |
|---|---|
| Projects | "Open BeeDee in Cursor" · "What did I change in BeeDee?" · "Start Metro for BeeDee" · "Run the tests of declutter" |
| Claude Code | "Ask Claude to fix the crash on the login screen in BeeDee" · "Ask Claude how the payment works in Practena" |
| Git | "Commit BeeDee with the message fix login" · "Push BeeDee" · "New branch login-screen in BeeDee" |
| Phones | "Which simulators are running?" · "Start the iPhone 17 Pro" · "Reload the app" |
| Computer | "Open Spotify and set the volume to thirty" · "Close Discord" · "What is my ping?" · "Start Valorant" |
| Files | "Tidy up my Downloads" · "Find my resume" · "Put the files back" |
| Life | "Timer 25 minutes" · "Remind me in an hour to take a break" · "How is the weather tomorrow?" |

## When it asks
- **Blue, no card:** reading, opening, playing, everyday scripts. It just does it.
- **Gold card, "May I?":** smaller things such as closing an app or a commit. A click, or say "yes".
- **Red card, "Needs your click":** Claude Code changing files, git push, deploy, release and prod scripts, new packages, moving
  many files, deleting (always to the bin). Only a click counts, never a voice.
- **Never:** passwords, payments, administrator rights, keys and `.env` files.

Ctrl+Alt+Backspace (Mac: Ctrl+Option+Delete) stops everything at once.

## Games
While a game runs on Windows, Jarvis turns the microphone off and takes its model out of the graphics card. It comes back by itself.

## For developers
    .tools\uv.exe run pytest                          the tests (Mac: .tools/uv)
    .venv\Scripts\python.exe checks\commands.py       40 spoken commands against the model, nothing is run
    .venv\Scripts\python.exe checks\voice.py          voice, name and hearing with files, no sound
    .venv\Scripts\python.exe checks\live.py           real sentences with a net under them
    npm --prefix ui run build                         after a change in ui/, the Windows window
    swift test --package-path mac                     the tests of the Mac app
    .venv/bin/python install/make-start.py            builds the Mac app next to the project, after a change in mac/

Ours: `work.py`, `steady.py`, `hearing.py`, `ears.py`, `phonon.py`, `models.py`, `kokoro.py`, `game_rest.py`, `providers/ollama_native.py`,
`tools/work_tools.py`, `tools/tidy_tools.py`, `tools/laptop_tools.py`, `tests/test_work.py`, `checks/`.
The two tests in `test_lan_models.py` about a loaded model fail while Ollama is running.

Licences: this code MIT; the "Hey Jarvis" model CC BY-NC-SA (not for a product you sell); Kokoro Apache-2.0;
espeak-ng GPL-3 (used to pronounce words).
