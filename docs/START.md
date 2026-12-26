# Jarvis: start here

## Get it
- **Mac** (Apple Silicon): from the [private project](https://github.com/smitvalture/jarvis/releases/latest), after signing in to GitHub.
  Open `Jarvis-…-Mac.dmg` and drag Jarvis onto Applications. macOS refuses the first start, because the app is not signed by Apple: System Settings → Privacy & Security → scroll down → Open Anyway. That is needed once.
- **Windows:** from the [download page](https://github.com/smitvalture/jarvis-downloads/releases/latest), without signing in.
  Open `Jarvis-…-Setup.exe`. If Windows says that it protected your PC: More info → Run anyway. A Jarvis that is there already is updated. To remove it: Settings → Apps → Installed apps → Jarvis; settings and conversations stay unless you tick them.

Python and its packages are downloaded once: about 3 GB on Windows, about 1.5 GB on a Mac, which asks at the first start.
For answers Jarvis needs an AI. You choose which one at the first start, and later in Settings → Models → Who answers:
- **AI on this computer:** free and private. Needs [Ollama](https://ollama.com) with a model.
- **My Claude subscription:** needs [Claude Code](https://claude.com/claude-code) on this computer, opened once and signed in with your own Claude plan. Requests go to Anthropic and count towards that plan's limits. If Claude can't answer, the AI on this computer does.

A key of another provider (OpenAI, Google and so on) works too.

## Update it
It updates itself. Once a day Jarvis asks GitHub for a newer version, downloads it quietly and installs it the next time Jarvis
starts, or at once with Settings → General → Restart Now. The switch "Install updates automatically" is there too; without it,
Check for Updates does the same by hand. Settings and conversations stay. An update that did not work is not tried again by itself.
Every update carries the owner's signature; Jarvis leaves anything else alone, even when it comes from the right GitHub page.

On Windows it needs no sign-in. On a Mac it needs one, once, because the Mac app is in the private project: it uses the one of
GitHub's `gh` program if that is on the computer. Otherwise make a key once on github.com (Settings → Developer settings → Fine-grained tokens;
only the repository `jarvis`; Contents: Read-only) and paste it where the update page asks for it.
The version before stays: on a Mac in the Trash, on Windows in `Jarvis-before-update-<date>` next to the Jarvis folder.

## Give it a name
Settings → General → Name. Every computer has its own, for example Jarvis on the Mac and Friday on the laptop. Then "Hey Friday" wakes only
the laptop, and saying one name ends the conversation of the other. A name has letters only and up to three words. Take names that
sound different: a computer called "Jarvis" would also answer to "Hey Jarvis Two". In a test with four computer voices Friday was
heard 12 times out of 12, Edith and Nova 8 times, Miss Minutes 7 times. Voice training is kept for each name, and helps.

## Start it
- **Windows:** double-click `Jarvis` in `C:\Users\<you>\Jarvis`. Closing the window keeps it next to the clock; right-click there to quit.
- **Mac:** open `Jarvis` from Applications (or, built from the project, from the folder that holds it). Closing the window keeps it in the menu bar; ⌘Q quits.

The first start takes about 15 seconds: it starts Ollama and lets the model read its instructions.

The window shows the globe, your last request and its answer, and nothing else. A card appears beside the globe when one
belongs to the request, such as the ping card for "What is my ping?". The clock button at the top right brings back the rest
of the conversation. Click the globe to talk. Settings → General changes the colour of the globe.

## Let it listen
Settings → Voice → turn on the wake word. From then on the microphone is on while Jarvis runs, and the sound stays on
this computer. Say "Hey Jarvis" (or the name you gave it), then what you want. "Voice training" there takes a few minutes and helps with accents.
The same page has the voice Jarvis speaks with. The natural voices also run on this computer.

After an answer Jarvis listens again without its name, so you can simply go on. Say "stop" (or click the globe) to end it;
then it waits for "Hey Jarvis" again. It also ends after five minutes without a word. While it listens like this, it takes
everything said in the room for a request. These follow-ups are always understood on this computer, even if you chose a cloud
service for hearing; only what follows the name or a click goes there. "Keep the conversation going" on the same page switches this off.

While a video or music plays from this computer's loudspeakers, Jarvis needs its name for every request, also for "yes": otherwise
it would take the video for you. While you speak to it, it turns the sound down, and up again afterwards. With headphones
nothing of this happens, because the microphone does not hear them.

Gold rings that follow your voice: it hears you. Blue waves going out from the globe: it speaks.

## The floating globe
While the Jarvis window is not in front, a small globe stays on top of your other windows. Drag it anywhere, click it to talk
or to stop, double-click it to open Jarvis. It goes away while a game runs. To hide it: right-click it on the Mac, or
Settings → Voice on Windows. The same menu on the Mac stops the listening: "Stop Listening" ends the conversation, and without the tick
at "Listen for “Hey Jarvis”" the microphone stays off until you set it again.

On a Mac, System Settings → Privacy & Security also has to allow Jarvis: Microphone (to hear), Accessibility (to close
windows and type), Screen Recording (only to look at the screen) and Automation (windows and keys, through System Events).
Jarvis → Settings → Permissions shows what is allowed at this moment, and "Allow…" makes macOS ask. From
1.8.2 on they stay after an update. After the step to 1.8.2 itself macOS has forgotten them, although the switches in System
Settings still look on: press "Allow…" once more.

## Things to say
| | |
|---|---|
| Projects | "Open the shop app in Cursor" · "What did I change in the shop app?" · "Start Metro for the shop app" · "Run the tests of the website" |
| Claude Code | "Ask Claude to fix the crash on the login screen in the shop app" · "Ask Claude how the payment works in the website" |
| Git | "Commit the shop app with the message fix login" · "Push the shop app" · "New branch login-screen in the shop app" |
| Phones | "Which simulators are running?" · "Start the iPhone 17 Pro" · "Reload the app" |
| Computer | "Open Spotify and set the volume to thirty" · "Close Discord" · "What is my ping?" · "Start Valorant" |
| Files | "Tidy up my Downloads" · "Find my resume" · "Put the files back" |
| Life | "Timer 25 minutes" · "Remind me in an hour to take a break" · "How is the weather tomorrow?" |

## When it asks
- **Blue, no card:** reading, opening, playing, everyday scripts. It just does it.
- **Gold card, "May I?":** smaller things such as closing an app or a commit. A click, or say "yes"
  within 20 seconds after the question. Later: "Hey Jarvis, yes".
- **Red card, "Needs your click":** Claude Code changing files, git push, deploy, release and prod scripts, new packages, moving
  many files, deleting (always to the bin). Only a click counts, never a voice. On a Mac it has to be a click of a real mouse or
  trackpad: clicks made by a program or through screen sharing do not count.
- **Never:** passwords, payments, administrator rights, keys and `.env` files.

Ctrl+Alt+Backspace (Mac: Ctrl+Option+Delete) stops everything at once.

## When something in Jarvis breaks
It first tries another way to do what you asked. Then it looks for the cause in its own code, prepares a repair and shows you a
card with the change. Allow tries it on a copy, puts it in, and your request goes on. Without that click nothing in Jarvis changes, and
nothing the AI wrote runs. The AI on this computer
does this. If it finds nothing, Jarvis asks whether Claude may look. All faults, Roll Back and the switch are on the Repair page.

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
    .venv/bin/python install/make-release.py          makes the downloads of a release in dist/ (on a Mac, with NSIS)

Ours: `work.py`, `steady.py`, `hearing.py`, `ears.py`, `phonon.py`, `models.py`, `kokoro.py`, `game_rest.py`, `providers/ollama_native.py`,
`updates.py`, `tools/work_tools.py`, `tools/tidy_tools.py`, `tools/laptop_tools.py`, `tests/test_work.py`, `checks/`.

Licences: this code MIT; the "Hey Jarvis" model CC BY-NC-SA (not for a product you sell); Kokoro Apache-2.0;
espeak-ng GPL-3 (used to pronounce words).
