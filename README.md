# JuniperAI

(Formerly Claude Voice; the Python package is still `claude_voice`.)

A voice companion for Windows with an animated desktop mascot. Its name is Juniper. Her app (Ctrl+Alt+J, or "Open
JuniperAI" in her right-click menu) has her conversation, her room, her thoughts and projects, what she remembers, the
Claude usage and the settings in one window; while it's open she lives in it, and when it's closed she's back on the
desktop. Say "Juniper, …" (or
"Claude, …") and it answers out loud, sees your screen, and controls the PC. You can also steer the mouse with your hand in front of
the webcam.

The brain is [Claude Code](https://code.claude.com) running in the background on your own Claude account,
so you don't need an API key. This is a personal project, not made by or affiliated with Anthropic.

## What it does

- **Talks and listens:** speech recognition runs on your PC and understands English, Hindi and Marathi.
  Replies are spoken, with subtitles in a speech bubble.
- **Has a character of its own:** steady tastes, opinions and projects that change slowly. It will disagree
  with you, and it doesn't invent memories or pretend to be human.
- **Quick commands:** opening apps, volume, media keys and finding files work instantly, without asking Claude.
- **Sees your screen:** ask about anything on it, or let it comment on what you're doing.
- **Shows documents:** finds the right page in your PDFs, Office files and notes, and holds it up on a floating
  panel with the passage marked.
- **Controls the PC:** apps, files, windows, keyboard and mouse. She uses judgement instead of asking: routine steps just happen, deleting goes to the
  Recycle Bin, programs are closed politely and overwritten files are backed up. Power and installing only when you ask; security
  settings, sending and running fetched code never.
- **Hand gestures:** move, click, drag and scroll by hand, with a small webcam picture in the corner.
- **Mascot:** a pixel critter that walks on your windows and reacts to what's happening. You can change
  its size and voice.
- **Phone:** use it from your phone's browser on the same Wi-Fi.

## Before you install: privacy

Claude Voice sees and hears a lot. Please know this first:

- **The microphone is always on** while it runs, waiting for "Claude". It also transcribes what your PC is
  playing. Audio is turned into text on your PC.
- **Screenshots and the text on your screen go to Claude** with your requests and with its own comments.
  Unasked comments are **on ("often") by default**.
- **Private and incognito browser windows are not hidden.** Windows whose title looks like a password
  manager, bank, payment page or key file are blacked out, but that goes by the title and can miss things.
- **Some replies use Microsoft's online voices** (Hindi, Marathi and the backup voice, or every reply in
  light mode), so that text goes to Microsoft.
- **Documents:** only folders you allow are searched, on your PC and only when you ask. The text of pages you discuss,
  and snippets of search results, go to Claude. Files that look private (bank papers, keys, ID numbers) can be shown
  to you but aren't read by Claude; that check goes by names and patterns and can miss things.
- **Webcam pictures stay on your PC.** The camera is only on while gestures are on.
- Memory, contacts, settings and logs are saved in the app's folder and never uploaded to GitHub.

To limit it:

- Right-click the mascot, then set **Comment on what I'm doing** to **Off**, or untick **Listening for "Claude"**.
- Set `CLAUDE_VOICE_SEE_ALWAYS` to `0` so screenshots are only sent when you ask about the screen. The window
  title and the text on your screen still go with each request to Claude.
- **Watch my screen with me** only affects how the mascot reacts. Unticking it does *not* stop screenshots.

She is lively, teases and argues, and may (rarely) swear. Edit `claude_voice/persona.py` and
`claude_voice/system_prompt.md` to change that.

## Install

**You need:**

- Windows 11, a microphone, and an internet connection
- A Claude account that can use Claude Code
- About 5 GB of free space, or about 10 GB with an NVIDIA graphics card (about 3 GB in light mode)
- Optional: a webcam for gestures, and an NVIDIA card for faster, more accurate speech recognition

**Steps:**

1. On this page, click **Code → Download ZIP**. Right-click the ZIP, choose **Extract All**, and put the
   folder somewhere permanent, such as `C:\Users\<you>\ClaudeVoice`. It runs from there, so don't move it later.

   Or with git:

   ```powershell
   git clone https://github.com/MonkeyD-Luffy56/ClaudeVoice.git
   ```

2. Open the folder that contains `install.ps1`, right-click an empty spot and choose **Open in Terminal**. Run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File install.ps1
   ```

   This installs what's missing (uv, ffmpeg, Claude Code), sets up Python, downloads the voices, and makes
   Claude Voice start with Windows. It can take a while, and it's safe to run again if something fails.

3. When it asks, type `y` to sign in to Claude Code, then type `/exit`.

4. The mascot appears on your screen. The first start also downloads the speech model, so give it a few minutes.

## What she's curious about

Juniper keeps her own list of questions and looks into one now and then while you're away from the keyboard (menu: **Juniper's own time**). Each
session goes on where the last one stopped, and the write-ups are in the `workshop` folder. Ask "what are you curious about?", or open
**What is it curious about?** in that menu. Choosing a question costs nothing; looking into it is one Claude session with web search.
Say "not now" when she brings something up at a bad moment: she keeps it for later and leaves you alone for longer.

She starts conversations and asks your opinion by herself, at any hour, but holds back in meetings, presentations, games,
when Windows' Do not disturb is on, and when you've said "be quiet". You can still set quiet hours from the menu or by voice.

She remembers what keeps coming up between you, running jokes and what you talked about last (menu: **What do we share?**),
has livelier and quieter days, and keeps her own opinions unless you give her a reason.

Small upgrades to her looks and movement she may try out by herself while you're away; anything else she proposes waits for
your click (menu: **Own time**, **Its improvements to the app**). Each upgrade is backed up, undone automatically if she doesn't
start properly, undoable from that menu and recorded in **Development history**.

## Claude usage

Small talk, everyday commands, reactions and animations never reach Claude. Glances at the screen do: at most 20 an hour
(`CLAUDE_VOICE_GLANCES_PER_HOUR`), or none with screen comments off. `usage.json` counts tokens per day, and the mascot menu's
list of abilities shows today's.

## Using it

- **By voice:** "Juniper, open Spotify", "Juniper, what does this error mean?"
- **By typing:** press **Ctrl+Alt+C** for the chat window. She writes back, and what she brings up on her own is kept there too
- **Everything else:** right-click the mascot for voice, size, gestures, phone and quitting

### Hand gestures

Say "Juniper, gestures on" and hold your hand up, palm facing the camera.

| Action | Pose |
|---|---|
| Move the cursor | Index finger up |
| Left click | Tap thumb and index finger together (twice for a double click) |
| Drag | Pinch thumb and index finger, then move; open to drop |
| Right click | Tap thumb and middle finger together |
| Scroll | V sign: hand up scrolls down, hand down scrolls up |
| Rest | Open palm or fist |

### Its own time

Juniper keeps an identity document (`identity.json`) with its tastes, your shared projects and how both change.
Everything in it is dated and marked established or tentative. In quiet moments it can run two kinds of session:

- **Reflection:** looks back over your recent conversation and may adjust its identity document (at most twice a day).
- **Exploration:** researches something it's interested in, or makes a small creative piece, and saves it in the
  `workshop` folder. This session can search the web, so it is never given your conversations, memory or screen.
- **Its own projects:** up to 4 at a time, in `workshop/Own projects`, with goals and progress it picks up again later.
  A project that contains anything from your conversations is worked on without the web.
- **Improvements to the app:** it works on a copy of its own code and may propose a small change. Only a few files
  (animation, room, panels, planner) can change, never permissions or safety code. **Nothing is applied until you read it
  and click Apply.** The old code is kept, and comes back by itself if the app doesn't start.

The last three share a limit of 4 sessions a day (2, 4 or 8 in the menu) and only run while you're away from the keyboard.
Python it writes runs in an isolated Windows container: no internet, no access to your files, 60 seconds at most.
**What can it do, and what needs my yes?** in the same menu lists every ability and whether it works right now.

Both use some of your Claude plan. Turn them off, start one yourself or open the workshop from the mascot's menu,
under **Juniper's own time**. You can also ask it for new animations ("make an animation for when I finish
something"); they appear under **Expressions**.

It also **starts conversations**, at most four a day, when you're at the PC and haven't talked for a while. It
doesn't in calls, games or videos, or during **quiet hours** if you set some (off by default; say "quiet hours from 1 am
to 9 am", "quiet hours on" for 11 pm to 8 am, or "quiet hours off"). Comments on your screen have their own setting. A small corner of the desktop holds
its furniture: clicks pass through it, it fades near your cursor, and you can hide it from the same menu.

### Feelings, keepsakes and continuity

Juniper has a small model of a character's feelings: 21 of them, each with a strength that fades at its own pace. They
colour how she talks and what she does in her room. She can also grow fond of things, and those stay. It's a simulation,
and she says so if you ask. Right-click → **Juniper's own time → How is it feeling?** shows the current state.

She knows whether the last session was closed, ended with the PC or stopped without warning, and tells you if a job was
cut off. Closing, resetting or deleting her is always up to you and nothing tries to prevent it.

**Memory backups** in the same menu: her memory, character, feelings, tasks and room are copied once a day into the `backups`
folder on your PC (the last 7, then one a week for a month), and you can go back to any of them. Something you ask her
to forget stays in older backups until they age out; delete the folder to remove it at once.

### Looking things up

"Juniper, look into how tidal power has done lately." She searches the web in the background, compares sources, writes it up in
her notebook (`workshop/Looked up`) and tells you what she found, up to 6 times a day (`CLAUDE_VOICE_RESEARCH_PER_DAY`). Only the subject is given to that
session. Subjects containing a name from your contacts are turned down, but a private detail phrased some other way
could get through, so keep them general.

### Tasks and bigger jobs

- "Remind me to call the bank at five", "what's on my list?", "I finished the report". Reminders are spoken by the app
  itself; if the PC was off when one was due, you hear it late. In a call they're shown instead.
- "Work on my project in C:\code\todo and add tests" or "make me a study plan for January". Juniper does this in the
  background and reports back. It asks the first time it works in a folder of yours and keeps a copy in `workshop/Backups`. It
  can only read and edit files in that one folder: no internet, no `.env` or key files. It can test Python in the
  isolated container, but runs no other programs. Reports, with the list of files that really changed, are in `workshop/Reports`. Say "stop working" to
  cancel. This uses your Claude plan like any Claude Code session.

Click the mascot while it's talking to interrupt it. It can't hear you while it speaks.

### Documents

Right-click the mascot, choose **Documents → Let it search a folder…**, then ask: "find my notes on tunnelling", "show me
the paragraph that says so", "compare it with the other paper", "put the formula on its own panel".

It reads PDF, Word, PowerPoint, Excel, text and picture files (not the old .doc, .xls and .ppt). Word and Excel files
show their text, tables and pictures in a simple layout, not exactly as printed. Files are never changed, copied or
kept open. Panels are ordinary 2D windows and use no graphics card memory of their own.

| Do this | With the mouse | With the keyboard |
|---|---|---|
| Go to the panels | Click one | Ctrl+Alt+D, then Tab for the next |
| Turn pages | ‹ and ›, or scroll past the end | Left and Right |
| Scroll, zoom | Wheel, Ctrl+wheel | Up and Down, + and -, 0 to reset |
| Move, resize | Drag the title, drag the corner | Ctrl+arrows, F for large |
| Select and copy text | Drag over it, right-click | Ctrl+A, Ctrl+C |
| Rotate, switch dark and paper colours | The buttons at the bottom | R, I |
| Explain, summarise, compare | Right-click | Menu key or Shift+F10 |
| Close | × | Esc |

### Memory use

When nothing is happening the mascot draws about 10 frames a second. After 5 minutes without speech the speech model
leaves the graphics card; after 10 minutes away from the PC the voice process stops too. Both come back by themselves.
Change the time with `CLAUDE_VOICE_REST_AFTER` (seconds). What it remembers is in `memory.db`; each message only brings
along the facts that fit it. What changed in the app is listed in [CHANGES.md](CHANGES.md).

### Phone

Right-click the mascot, choose **Connect phone…** and follow the steps. The phone must be on the same
network. If Windows asks about network access, allow it for private networks only. For Siri, see the
[iPhone Shortcut guide](iPhone%20Shortcut%20guide.md).

## Settings

Most settings are in the mascot's menu. The rest are in `claude_voice/config.py`, and each can be changed
with an environment variable called `CLAUDE_VOICE_<NAME>`:

| Variable | What it does | Default |
|---|---|---|
| `CLAUDE_VOICE_MODEL` | Claude model; `haiku` uses the least of your plan | `claude-opus-5-5` |
| `CLAUDE_VOICE_COMMENTARY` | Unasked comments: `off`, `sometimes`, `often` | `often` |
| `CLAUDE_VOICE_REFLECT_PER_DAY` | Most reflections in a day; `0` for none | `2` |
| `CLAUDE_VOICE_OWN_SESSIONS` | Most sessions of its own in a day (exploring, projects, improvements); `0` for none | `4` |
| `CLAUDE_VOICE_STARTS_PER_DAY` | Most conversations it starts in a day; `0` for none | `3` |
| `CLAUDE_VOICE_SEE_ALWAYS` | Send a screenshot with every request to Claude | `1` |
| `CLAUDE_VOICE_HEAR_PLAYBACK` | Transcribe what the PC is playing | `1` |
| `CLAUDE_VOICE_PERFORMANCE` | `auto`, `full` or `light` (see [Slower PCs](#slower-pcs)) | `auto` |
| `CLAUDE_VOICE_REMOTE` | Phone access | `1` |
| `CLAUDE_VOICE_COUNTRY_CODE` | Added to 10-digit phone numbers; change it outside India | `91` |
| `CLAUDE_VOICE_CAMERA` | Which webcam to use | `0` |

For example, run `setx CLAUDE_VOICE_COUNTRY_CODE 44`, then sign out of Windows and back in.

## Slower PCs

Claude Voice has a **light mode**. It turns on by itself on PCs with about 8 GB of memory or less, 4 processor
threads or fewer, or fewer than 6 cores and no NVIDIA card. To choose yourself, right-click the mascot and open
**Performance**, or install with `powershell -ExecutionPolicy Bypass -File install.ps1 -Light` (or `-Full`).

| | Full | Light |
|---|---|---|
| Speech recognition | Large model (NVIDIA) or `small` | `base`: faster, but makes more mistakes, most of all in Hindi and Marathi |
| Voice | Offline blended voices | Microsoft's online voice |
| Hears what the PC plays | Yes | No (`CLAUDE_VOICE_HEAR_PLAYBACK=1` turns it on) |
| Mascot | 60 fps | 30 fps |
| Checks the screen | 4 times a second | Twice a second |

If it's still slow, leave hand gestures off and set **Comment on what I'm doing** to **Off**. If you installed in
light mode and switch to Full later, run `install.ps1 -Full` to get the offline voices.

## If something goes wrong

- **No mascot:** double-click `Start Claude Voice.cmd`, then look at the end of `claude_voice.log`.
- **It doesn't answer:** open a terminal, run `claude`, and check that you're signed in.
- **It doesn't hear you:** check the default microphone in Windows, or set `CLAUDE_VOICE_MIC` to part of
  your microphone's name.
- **Gestures slip:** use more light and keep your whole hand in the picture. The corner label shows what
  it thinks you're doing.

The log can contain what you said and what was on your screen, so read it before sharing it with anyone.

## Update or remove

- **Update:** quit from the mascot's menu, run `git pull` (or copy a new ZIP over the folder), then run
  `install.ps1` again.
- **Remove:** quit it, delete "Claude Voice" from the Start menu and from the Startup folder (press
  **Win+R** and type `shell:startup`), then delete the app's folder.

## Run from source

```powershell
uv sync                # add --extra gpu with an NVIDIA graphics card
uv run python -m claude_voice.app
```
