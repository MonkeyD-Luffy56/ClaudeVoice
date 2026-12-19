# Claude Voice

A hands-free voice assistant for Windows with an animated desktop mascot. Say "Claude, …" and it answers
out loud, sees your screen, and controls the PC. You can also steer the mouse with your hand in front of
the webcam.

The brain is [Claude Code](https://code.claude.com) running in the background on your own Claude account,
so you don't need an API key. This is a personal project, not made by or affiliated with Anthropic.

## What it does

- **Talks and listens:** speech recognition runs on your PC and understands English, Hindi and Marathi.
  Replies are spoken, with subtitles in a speech bubble.
- **Quick commands:** opening apps, volume, media keys and finding files work instantly, without asking Claude.
- **Sees your screen:** ask about anything on it, or let it comment on what you're doing.
- **Controls the PC:** apps, files, windows, keyboard and mouse. Risky actions wait for a spoken "yes".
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
- **Webcam pictures stay on your PC.** The camera is only on while gestures are on.
- Memory, contacts, settings and logs are saved in the app's folder and never uploaded to GitHub.

To limit it:

- Right-click the mascot, then set **Comment on what I'm doing** to **Off**, or untick **Listening for "Claude"**.
- Set `CLAUDE_VOICE_SEE_ALWAYS` to `0` so screenshots are only sent when you ask about the screen. The window
  title and the text on your screen still go with each request to Claude.
- **Watch my screen with me** only affects how the mascot reacts. Unticking it does *not* stop screenshots.

The assistant has a blunt sense of humour and may swear. Edit `claude_voice/persona.py` and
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

## Using it

- **By voice:** "Claude, open Spotify", "Claude, what does this error mean?"
- **By typing:** press **Ctrl+Alt+C**
- **Everything else:** right-click the mascot for voice, size, gestures, phone and quitting

### Hand gestures

Say "Claude, gestures on" and hold your hand up, palm facing the camera.

| Action | Pose |
|---|---|
| Move the cursor | Index finger up |
| Left click | Tap thumb and index finger together (twice for a double click) |
| Drag | Pinch thumb and index finger, then move; open to drop |
| Right click | Tap thumb and middle finger together |
| Scroll | V sign: hand up scrolls down, hand down scrolls up |
| Rest | Open palm or fist |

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
