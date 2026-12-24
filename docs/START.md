# Jarvis: start here

## Start it
- **Windows:** double-click `Jarvis` in `C:\Users\<you>\Jarvis`. Closing the window keeps it next to the clock; right-click there to quit.
- **Mac:** double-click `Jarvis` in the `Jarvis` folder in your home folder.

The first start takes about 15 seconds: it starts Ollama and lets the model read its instructions.

## Let it listen
Settings → Voice → turn on the wake word. From then on the microphone is on while Jarvis runs, and the sound stays on
this computer. Say "Hey Jarvis", then what you want. "Voice training" there takes a few minutes and helps with accents.

On a Mac, System Settings → Privacy & Security also has to allow Jarvis: Microphone (to hear), Accessibility (to close
windows and type), Screen Recording (only to look at the screen).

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
    npm --prefix ui run build                         after a change in ui/

Ours: `work.py`, `steady.py`, `hearing.py`, `kokoro.py`, `game_rest.py`, `providers/ollama_native.py`,
`tools/work_tools.py`, `tools/tidy_tools.py`, `tools/laptop_tools.py`, `tests/test_work.py`, `checks/`.
`tests/test_desk.py::test_weather_and_urgent_messages_become_todos_once` of the original depends on the date and fails.
The two tests in `test_lan_models.py` about a loaded model fail while Ollama is running.

Licences: this code MIT; the "Hey Jarvis" model CC BY-NC-SA (not for a product you sell); Kokoro Apache-2.0;
espeak-ng GPL-3 (used to pronounce words).
