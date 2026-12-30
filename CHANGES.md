# What changed in the app

Newest first. Every entry is a set of git commits, so each one can be undone; the tag `before-optimise` is the
state before the work of 20 December 2026 and `before-person` the one before the inner life was added. Juniper reads the newest heading once and notes it in her log.
`before-autonomy` is the one before her own projects. She can propose changes to a few files of the app, which the
user applies; she can't change her permissions or this file.

## Desk mascot: eyes at ~34 fps, faster cable checks

- The board's eyes went from 7.5 to about 34 fps (sketch changes in the DeskMascot repo). The board's frame-rate report now says where the time goes, and ClaudeVoice logs it every 20 s.
- The faster-cable handshake now needs the board's own "u" reply line (a stray letter in another message could pass before). It runs at 2,000,000 baud on this cable.

## Desk mascot as a little display: your cursor, web pages, Juniper walking on it (deskdisplay.py, deskbrowser.py)

- tools/desk-display/install.ps1 adds a 480x240 virtual monitor (the signed Virtual Display Driver, release 25.7.23; uninstall.ps1 removes it): the desk mascot's two screens beside your screen. Your cursor goes onto it and the board draws it over its eyes. Windows that land there are moved back to your main screen.
- Links Juniper opens go to a small browser on its left screen (its own Chrome profile, phone layout fitted to 240x240), with both eyes small on the right screen and her walking under them. Click, scroll and type there with your cursor (Alt+Left: back); "close the tab", "put it on my screen". Private-looking pages are blacked out. Only the parts of the page that change are sent.
- Her visits are now drawn by the board (her pose once, then just where she is), over the eyes, which stay put; she wanders across both screens. Drop her onto them from the PC screen, or pick her up there and carry her back.
- The board redraws only what changed (up to 30 fps), and the cable is asked to go faster (falls back to 115200 by itself).

## Desk mascot: videos, Juniper visiting its screens, eyes that hear you (deskshow.py, deskbuddy.py)

- "Play *name* on the desk mascot" (or ask her) plays a video file from your folders on its two round screens; sound plays on the PC; "stop the video" ends it. Frames go one at a time over USB (120x120, 16-bit) or Wi-Fi (80x80, 8-bit), and the board says when each is drawn, so nothing piles up; frames are skipped to keep time with the sound. Local files only.
- Now and then (or "go to the desk mascot") Juniper walks off the side of the PC screen and appears on the robot: in on one eye, across the gap to the other, a wave, and back onto the PC screen at the side she left. She keeps talking and her moods show; "come back" brings her back early. Not while it's playing a video or unlinked.
- While you talk to her, its eyes widen with how loud you are (only a 1-9 level is sent, never sound).
- New desk action for her: video / stop / visit / back.

## Desk mascot: chat with Claude, Wi-Fi, more expressive eyes (deskbuddy.py)
- Fix: the board's port wasn't found on PCs where its serial port is USB interface MI_01 (it looked only at MI_00), so it never linked and no code showed. Now all its interfaces are looked at, and the log says once when no board is found or its port can't be opened.
- Wi-Fi link: a board that goes quiet for 20 s (it reports its fps every 2 s) is let go and looked for again, so its switching between Wi-Fi and Bluetooth by itself is followed.
- The page's Reset button sends G1: a new chat code is made (at most one every 30 s) and shown on the eyes.
- The DeskMascot phone page's chat now goes to Claude (as Juniper) instead of Gemini: the page sends the text to the board over Bluetooth, the board passes it on by USB, and ClaudeVoice answers through the same ask_remote path as the phone app; replies go back to the page in pieces and are typed on the eyes. The page must send a 6-digit code shown on the eyes ("Show code"; kept in desk_code.txt, which git ignores; never logged); five wrong codes lock it for ten minutes; anything that would need a yes gets a no from the desk ("ask on the PC or in the phone app").
- Wi-Fi: with Wi-Fi set in the sketch (arduino_secrets.h) the board takes the same lines on TCP port 8766; ClaudeVoice looks for it only among devices on this PC's Mobile Hotspot (192.168.137.x, from arp) and at CLAUDE_VOICE_DESK_MASCOT_HOST. No network scanning.
- The board's clock is set to the PC's when linked; the eyes follow her across the screen while she moves; her sad and annoyed moods have their own faces.
- Tests: 8 more in tests/test_deskbuddy.py (code, lockout, no yes, code on the eyes only, clock, looking, moods, hotspot addresses). Needs a restart of ClaudeVoice and the new sketch uploaded.

## Juniper on the desk mascot (deskbuddy.py)
- The DeskMascot twin-eye robot (Arduino UNO R4 WiFi, sketch DeskMascotTwin.ino in the portfolio-dev repo) now follows her over its USB cable: thinking, talking (eyes bounce with her voice), listening, asleep, her moods, and what she says typed as subtitles; its phone page keeps working over Bluetooth and shows "Juniper linked". She only writes to a UNO R4 WiFi that answers "J?" as the desk mascot (anything else gets that one question and is left alone), lets go of the port while the Arduino IDE compiles or uploads and whenever writing fails, and says goodbye when she closes. No new packages (Windows serial through ctypes). Off with CLAUDE_VOICE_DESK_MASCOT=0. Tests: tests/test_deskbuddy.py (7, with a pretend board; the real port isn't opened). Needs a restart of ClaudeVoice, and the new sketch uploaded to the board.

## Desktop Juniper: physics and the screen's edges (app.py)
- The phone's physics, on the PC: a throw is the mouse's real speed over its last tenth of a second (stop before letting go and she's put down, not thrown); a little air drag, a top falling speed, small bounces after hard landings and a skid along the floor (off the end of a window, she falls). Edges: a hard throw splats her on a side of the screen (she clings, slides, pushes off), the top of the screen bonks her head. Climbing: now and then she walks to a side of the screen and climbs it, has a look round and leaps off, or goes all the way up and hand over hand along the top before dropping; and she can climb the side of the window you're using (one that reaches down to the taskbar) and step onto its top, letting go if you move, hide or minimise it.
- Kept from tangling: being picked up ends any climb; anything she's needed for (listening, thinking, talking, acting) brings her down first; "come here" and her own hop-onto-a-window get her off the wall first; dance or sleep asked for up there happens once she lands; theater mode, going into the app window and the room corner all reset or skip climbing; she only climbs from the taskbar, never from a seat or in the room. Tests: tests/test_edges.py (12, on a pretend screen and clock; no windows touched). Needs a restart of JuniperAI to take effect.

## Android app (android/)
- Phone Juniper: better physics, the screen's edges, a size bar. Throws use the finger's real speed (VelocityTracker); a little air drag, a top falling speed, small bounces after hard landings and a skid along the floor. The screen's edges are now things to meet: hard throws splat her against a side (she clings, slides, pushes off), the top under the status bar bonks her head, and now and then she climbs a side edge on her own, has a look round and leaps off, or climbs to the top and goes hand over hand along it before dropping. Fixed the overlay shiver: the window moved and the picture inside it was redrawn separately, so they could land a frame apart; the window now moves in whole pixels with the picture fixed inside it, and resizes less often. Small / Medium / Large became a "Her size" bar (50%–200%, live while dragging; sizes snap to half pixels so she stays crisp). Checked by simulating her logic on the PC (climb, hang, drop, wall throw, dizzy) and on BlueStacks (wall throw, ceiling bonk, a climb and leap, the size bar), no crashes.
- Juniper on the phone is now the same critter as on the PC, at 30 frames a second: `Rig.java` ports the spring rig and 32-bit look (rig.py, sprites.py, pixel32), `Critter.java` ports her behaviour (walking with the rig's own walk cycle and lean, idle acts, props, fidgets, blinks, glances, picked up / thrown / dizzy / sulking, talk-think-listen with the PC's expressions). The overlay window now covers only her and what she holds, so it doesn't block taps. The app's header, Juniper tab and chat welcome show her live too. Tested on BlueStacks: about 30 fps while dragged, 90% of frames drawn in 6 ms or less, no crashes.

- Tested on BlueStacks (Android 9): pairing, chat, Yes/No questions, voice settings and Hear it, the floating Juniper (walk, drag, tap, Hide her) and the Claude tab all work. Fixed there: her pictures were missing (aapt2 on Windows stored asset paths with backslashes; assets now go in with jar), tab labels sat left of their icons, button bottoms were cut off, Send did nothing while she was still reading a reply (it now queues), "Hide her" came back when the app was reopened (it now switches her off), and Hear it with no phone voice installed now says so.
- JuniperAI.apk: a native Android app (no web page inside; ~80 KB), built by android/build.sh with the Android SDK alone.
  - Chat: through your PC (same Claude, memory and PC tasks); her Yes/No questions as buttons; the mic button.
    Long-press a message: copy, ask Claude about it, read aloud. Her own-time watching stays on the PC.
  - Claude tab: your Claude account inside the app (claude.ai, signed in once with email; Google/Apple sign-in
    can't work inside apps). No bridge to the app or PC; only claude.ai/Anthropic pages open there. "Send selected
    text to Juniper" and "Open in the Claude app" buttons.
  - Claude app: hand-off buttons (offline banner, long-press Send, message menu) put your text into the real Claude
    app (or the Claude tab if it isn't installed); "Share → Send to Juniper" from the Claude app or anywhere fills the chat box.
  - Juniper over other apps (overlay permission): walks, sits, naps, dances; drag her, tap to open; size, wander;
    hidden from the notification; pauses with the screen off.
  - Voice: her PC voice (preset, mix-in, pitch, size, speed, Hear it in her real voice), the phone's Android voices,
    and which one reads replies (or off).
  - Pairs with the 6-digit code from "Connect phone…" and then trusts only that PC's certificate.
- Phone server: /api/voice_settings and /api/tts?pc=1 (her offline voice as WAV).

## 23 December 2026: more window sessions, about 40% fewer tokens each

Tag `before-cheapwatch` is the state before.
- "How much she watches": A little 4, Normal 8, A lot 12 sessions a day (15 minutes of watching each); default 8.
  While you're using the PC, a random 15 to 30 minutes between sessions (drawn anew after each); while you're
  away (5 minutes without input, or locked), no wait at all. A paused session resumes after 3 minutes when you're away.
- A session paused (the connection was down, or you opened her Chrome) no longer uses up one of the day's; it goes on
  ten minutes later.
- The one Claude run after a session is smaller: the transcript and pages are cut down here to their start and the
  passages that share words with her question (4,500 and 2,500 characters, was 9,000 and 4,500), two smaller
  pictures when there's a transcript (four without), a shorter description and an 80 to 180 word note. Measured on a
  sample session: about 4,200 input tokens instead of 7,000.

## 23 December 2026: her Chrome you can sign in; chat fixes; network errors pause her window

Tags `before-chatfix`, `before-chatfull`, `before-herchrome` are the states before each.
- Chat: new messages didn't show once the history held 300 (the windows counted by length). Now by a running total;
  past 300 the oldest 100 go to chat_archive/<year-month>.jsonl (passwords and codes blanked). And a share she
  brought up no longer crashes the next message; a failure while answering is noted instead of silencing her.
- "Open her Chrome (sign her in)…" in her menu, and a "Juniper (Chrome)" desktop shortcut: her_browser opened as a
  normal Chrome nothing controls (Google refuses sign-in to a controlled one), named Juniper. Her window steps aside
  and doesn't start (or use up a session) until you close it; her Chrome and yours on that folder are told apart, and
  yours is never closed. Chrome 136+ won't let a program drive a profile in your own Chrome folder, so she isn't there.
- Her window: on a connection or certificate error it shows a blank page, tries again after 20 s, 1 and 2 min, then
  pauses the session to go on later.

## 23 December 2026: no both-hands gestures (zoom, rotate)

Tag `before-nozoom` is the state before. Removed, as asked: both hands pinching no longer zoom (pulled apart/together)
or rotate (turned). The left-hand extras stay (Ctrl, Shift, V scroll, volume dial, counting, slider), and the
left-hand Ctrl pinch now holds Ctrl at once instead of waiting a third of a second to rule out a zoom. Manual updated.

## 23 December 2026: counting, slider, wave and rotate; no pause gesture

Tag `before-fourmore` is the state before. The manual is updated.
- Left hand, held still: 1 / 3 / 4 / 5 fingers = play/pause, Task View, show desktop, mute, once per hold; your own in
  settings.json "gesture_shortcuts" (names or keys like "ctrl+shift+t"). Two fingers stay the scroll V.
- Left thumb slid along the raised index finger = fine scrolling (a quarter notch per step).
- Open palm shaken side to side three times = a wave: Juniper says hi and comes to the cursor. Alt+Tab now opens
  once the swiping hand stops (a fraction of a second later), so a wave's first shake isn't a swipe.
- Both hands pinching, turned around each other = rotate, a quarter turn per quarter turn: Ctrl+R in Windows Photos
  only; elsewhere nothing is pressed (Ctrl+R reloads web pages) and the label says so.
- Removed, as asked: both open palms held still no longer pause gesture control.
- tests/test_gestures.py: 77 checks. Not yet tried with a real webcam.

## 23 December 2026: two hands and more fingers for gestures

Tag `before-twohands` is the state before. The manual with pictures: "Hand gestures manual.pdf" (and .txt).
- Mouse hand: thumb to ring finger = middle click, thumb to little finger = Back. An open palm swiped sideways opens
  Alt+Tab; move the open palm left or right to choose, make a fist (or lower the hand) to switch. Thumbs up or down,
  held half a second, answers Juniper's yes/no questions (voice or chat), and does nothing otherwise.
- Second hand (left; the right one stays the mouse): pinch = hold Ctrl, thumb to middle = hold Shift, V = scroll,
  thumb to ring and turn = volume dial. Both hands pinching and pulled apart or together = zoom (Ctrl + wheel).
  Both open palms held still for a second pauses gesture control, and again carries on.
- Held keys are always let go: when the hand opens or leaves, on pause, when gestures turn off, after an error, and
  Alt after 20 s at most.
- Looking for a second hand costs as much as tracking one, so it's done on every 6th picture while one hand is up
  (+14% work), and on every picture only while two are up (about twice the work).
- Tested with made-up and photo hand positions and a stand-in keyboard and mouse (tests/test_gestures.py, 63 checks),
  and the real tracking model on sample photos. Not yet tried with a real webcam and hands.

## 23 December 2026: you can use her window

Tag `before-yourturn` is the state before. Point at her window and tap Alt: it turns solid while your pointer is on
it; click it and it's yours (or "Let me use it" in her menu, "Let me use her window" in Settings). While it's yours
she doesn't touch it or start anything in it, and it keeps the keyboard. After 45 s away from it (or "Give it back")
it's hers again: she goes back to her own video where she was, muted.
- Chrome's mute switch is gone so you can unmute a video while it's yours; she mutes hers in the page and checks it
  every second, pages may not start sound on their own, and she doesn't load the media of pages she reads.
- If the web search doesn't answer, she searches Wikipedia instead (with fewer words if needed).
- Tested on this PC with a script standing in for your clicks (it opened another video in her window): solid and
  clickable while yours, nothing counted, handed back after 6 s (shortened for the test), back on her video at her
  place, muted. Not tested: a real Alt tap and click by you.

## 22 December 2026: her own window

Tag `before-window` is the state before (pyproject.toml and uv.lock also copied to backups/before-window). In her own
time she now opens a small window of her own in the bottom-right corner, searches YouTube and the web, watches a short
video (muted) and reads a page or two, then makes sense of it in one Claude run and writes a note in her notebook.
New: claude_voice/browsing.py (her window), claude_voice/presence.py (are you here). New dependencies: playwright, psutil.
- Her window is a separate Google Chrome with its own profile (her_browser/), never yours or Edge, signed into
  nothing. Only her Chrome is ever closed, told apart by that profile folder.
- It never keeps the keyboard: if Chrome takes it as it starts, your window gets it back within about 0.2 s. It is
  always on top but small (400 px wide while you're here, 640 while you're away), fades when your pointer is over it
  (hold Alt to see it), and goes invisible and click-through while something full-screen is in front (games,
  presentations, videos). Its sound is off. Moving or resizing it yourself is kept.
- It runs whether you're at the PC or away (keyboard and mouse idle time and the lock screen only; no camera or
  microphone). Away: sessions come sooner and play at 360p; here: 240p, and not in quiet hours.
- Limits (Settings, Her own time): 4 sessions and 60 minutes of video a day by default (or 2/8), at most 1.2 GB of
  memory for her Chrome, low priority, no GPU; it waits while the PC is busy and a page that's too big is skipped.
- Settings and the mascot's menu (Its window) can hide it (it goes on watching), pause it, stop what's playing, or
  turn it off. Closing the app closes her Chrome.
- What she's in the middle of (video, position, pages, pictures, question) is kept in her_window.json and her
  workshop's .window folder, so a session cut off by a pause, a restart or a shutdown goes on from where it was.
- Her note says exactly what she watched (how much of it, with or without its transcript) and read; its sources are
  only the pages she really opened. Ads are waited out (or skipped with YouTube's skip button inside her page),
  never blocked; she watches nothing that needs a sign-in or DRM.
- Still one Claude run per session (with up to 4 pictures from the video); playback and the window are plain Python.
- Tested on this PC (real Chrome and YouTube): search, transcript, placement, keyboard, hiding, pausing, resuming,
  priority, page reading, cleanup, and one full session with a real Claude run. Away mode, quiet hours and
  full-screen were tested with stand-ins only (tests/test_window.py).

## 22 December 2026: her own pointer

Tag `before-pointer` is the state before. Her clicks no longer need your mouse: claude_voice/hands.py presses buttons,
links, tabs, check boxes and menus, scrolls, and fills text fields through Windows UI Automation (what screen readers
use), so your pointer doesn't move and your window keeps the keyboard. A small orange pointer of hers shows for a
moment where she pressed. New dependency: comtypes.
- Used first for every left click, click_text, scroll with a position and typing into a field at a position, asked
  or not. When something can only be done with a real mouse (right-click, drag, some games), she uses yours only if
  nobody has touched it for 1.5 s; otherwise she says it needs your mouse.
- On her own she can now act while you're at the PC too, with her own pointer only: no switching or opening windows,
  no typing where you type. She never presses things named send, buy, pay, order, subscribe, delete, confirm, follow,
  like and the like on her own, and never closes, deletes, writes files or starts more Claude work on her own.
- Keys can go to one window by its title ({"keys": "k", "title": "YouTube"}) without your keyboard; browsers mostly
  take single keys, but it can't be confirmed. Media keys (play/pause) always work.
- Some apps bring themselves to the front when pressed this way (Edge does, once); your window gets the focus back
  within a moment. Edge doesn't show a page to screen readers while the display is off, so then her pointer can't
  press anything in it (she's back to your mouse when you're away).
- Tested on a page in a separate InPrivate Edge window: button, link, check box, text field and scrolling worked, a
  Delete button was refused, your pointer never moved and your window kept the focus; keys sent to it didn't arrive.

## 22 December 2026: she can use the PC on her own

Tag `before-hands` is the state before. "Let her use the PC on her own" (Settings, Her own time; on) lets the actions
in her glances and openings run, not only opening her app and hopping onto windows: pausing a video you walked away
from, skipping an intro, playing with a page, opening something to show you.
- Only while you haven't touched the mouse or keyboard for 4 seconds, and never while she's doing something you
  asked; she stops as soon as you move the mouse.
- The rules for when nothing was asked: nothing sent (drafts stay drafts), bought, deleted, installed, no power or
  settings changes. Every time is written in "What she did on her own" in the app.
- No extra Claude calls: these ride on the glances and openings she already makes, and aren't checked afterwards.

## 22 December 2026: JuniperAI, one window for all of her

Tag `before-ui` is the state before; the data files were copied to backups\before-ui. Nothing was rebuilt: the
window (claude_voice/hub.py) is a tkinter window in the same process, reading the same objects and files the rest of
the app uses. It doesn't call Claude; drawing it costs no tokens.
- Renamed JuniperAI (window title, menu, "Start JuniperAI.cmd", the installer's shortcuts). The Python package is
  still `claude_voice`, so imports, settings and her data are untouched.
- Ctrl+Alt+J or "Open JuniperAI" in her menu. Home (her, her mood, what she's doing, discoveries, projects, the last
  messages), Conversation (the written chat with her reply streaming in, Yes/No, talk/stop buttons; Ctrl+Alt+C opens
  it here, the small chat window is still in her menu), Her room, Thoughts, Projects, Memories, Activity & usage,
  Settings.
- While it's open she lives in it: the desktop mascot steps in, moves and talks there, and goes back to the desktop
  when you close or minimise it. Closing it never quits; "Quit JuniperAI" does.
- Her room: the same Room, room.json and drawing as her taskbar corner. Click a piece to see what it is; send her
  there (she uses it, and her feelings count the visit), move it, put it away, bring one out, switch corners. What she
  designs or rearranges on her own shows up with a note, without reloading. The corner on the desktop still works.
- Thoughts and Projects show her curiosity and ventures records in full: hypotheses, findings with how sure she is,
  rejected explanations, open questions, next steps, history and files (files are shown as text, never run).
- Memories reads memory.db, together.json and heart.json; it doesn't keep a copy. Read only.
- Activity & usage: calls, new, cached and written tokens, screenshots, by kind of call, for today, 7 and 30 days,
  and a 14-day chart, from usage.json. Days before today only have the two old coarse kinds.
- Settings: the same switches as her menu, plus her model and effort (Opus 5.5, low effort as now; Sonnet 5.5,
  Haiku 5.5, Fable 5.2; low, medium, high or default). A change is saved and starts a fresh conversation.
- She can open the window herself ("app", never taking the keyboard; can be turned off in Settings) and hop onto a
  window by its title ("perch", only if its top edge is visible). From things she says unasked, only these two run;
  mouse, keys and the rest of the PC still wait for you to ask. Inside a browser she uses focus, click, keys
  (play/pause) and scroll as before, when asked.

## 22 December 2026: the same her on fewer tokens

Tag `before-lean` is the state before; the data files were copied to backups\before-lean. Opus is still her only
brain, nothing local thinks for her, and no feature was taken out.
- Every Claude call is counted by kind (conversation, spoken, opening, overheard, screen, action planning and
  checking, curiosity, reflection, own projects, self-improvement...) with new, re-read and written tokens, time and
  pictures; "What she used of your Claude plan" in what she can do shows today and the last 7 days.
- Speech without her name is sorted here first. It reaches Claude only when it's likely for her: a request while
  you're at the PC, "hey ...", carrying on a talk, "have you ..." soon after. TV lines, songs, repeats and thanks
  stay local. On last week's 221 real overheard lines: 7-19 would have been sent instead of 221, and every one that
  was really for her still is.
- Glances wait for 40 s on the same view, skip while you type, and skip a screen mostly like one she remarked on in
  the last 2 hours. A screenshot goes along only when the text can't show it (video, games, little text, a problem,
  drafting); spoken requests likewise, unless you ask her to act or to look.
- Glances run in their own conversation (same model, instructions, memory and her), restarted at 20k-30k tokens and
  after 15 quiet minutes, and reuse the main conversation's instructions word for word so Claude reads them from
  its cache. What she says there still reaches the conversation you talk in.
- Conversations start fresh by size (24k at a pause, always at 48k) instead of after 40 messages.
- Measured, same 27-event workload on real Claude, before against after: 25 calls to 20, 14 screenshots to 4,
  total tokens 686k to 338k (-51%), re-read 639k to 303k (-53%), new 44k to 32k (-27%), written 3.4k to 3.2k.

## 21 December 2026: written replies appear as she writes them

- The chat window shows her reply while Claude is still writing it ("writing…", updated a few times a second), then
  swaps in the finished line. Measured live: her first words show 1.1-2.1 s after you send, where the whole reply
  used to appear only after 2.5-3.8 s. The text in progress is never saved; only the finished reply is kept.
- The state before this is the tag `before-fastchat`.

## 21 December 2026: reading the moment more accurately

Found by replaying realistic conversations through the classifier before changing anything:
- The moment can carry over: a short follow-up ("why though?", "and then what?") stays in the explanation, debate or
  hard time it follows, while a message with its own signal ("quick, ...", "lol thanks") switches the moment. Before,
  "why though?" after an explanation counted as a quick question, and "I'm freaking out" about an exam wasn't seen as a hard time.
- Being disagreed with isn't being wrong: "that's wrong" about a matter of taste counts as "disagreed" (a sign the
  conversation is alive), and only corrections that sound factual count as her mistake.
- "tl;dr lol" about a three-character answer is a joke, not a complaint; a short question back counts as engagement.
- Verdicts on her own changes also compare how often conversations kept going and how often she changed her mind:
  more laughs with shorter conversations is called "pleasing, not better", and giving in more often is flagged.
- Her instructions add: moments change mid-conversation, don't mention the list, give in to evidence, not to pushback.
- The state before this is the tag `before-perceptive`.

## 21 December 2026: reading the moment

- outcomes.py now learns by the kind of moment: each message is guessed locally to be asking for detail, a quick
  question, banter, a hard time, a debate or plain chat, and reactions to her replies are counted per kind and per
  reply size. So "too long" on quick questions makes quick answers bare without cutting the depth you ask for, a joke
  that landed wrong in a hard moment makes her straight first, and debates you wave off get her point once, then let go.
- New reactions: "not the time" / "I'm serious", "let's drop it", "tell me more"; "went on talking" counts as a good sign.
- Silence is neutral: an unanswered remark is kept but never counts against it. Patterns need at least 3 cases
  (except a joke at the wrong moment) and rates are smoothed.
- What she brings up is judged by how many turns it led to, not only whether it got a reply.
- Her instructions say these are observations, not orders: she keeps her style, opinions and surprises, and doesn't
  assume how you feel.
- Self-improvement: when one of her changes is applied, the rates are saved; 5 days and 8 replies later the rates after
  are compared and the verdict (better, worse, about the same) goes to the development history and her next session.
- The state before this is the tag `before-social`.

## 21 December 2026: she learns from how her talk lands

- outcomes.py counts, on this PC and with no Claude calls, how what she says lands: whether what she brings up herself
  (openings, shares, questions for your view, screen remarks) is taken up, brushed off or left unanswered; how you react
  to her replies (laughing, "too long", "you already said that", "that's wrong", "you sound like a bot"), in writing or
  out loud and after short or long replies; and whether talks changed her mind or she kept her view. Only labels and
  counts are kept (outcomes.json), never the words.
- Once there's enough (5 events in 14 days), a few lines with advice go into her instructions, so the next conversation
  already adjusts. The same measurements go to her self-improvement sessions as lessons to fix first.
- The state before this is the tag `before-evolve`.

## 21 December 2026: conversations move her thinking

- Until now her questions only moved on in her own research sessions; what you said about them was forgotten. Now a reply
  can carry "rethink": your view, her new hypothesis and the reason, a finding or a correction, a new open question.
  curiosity.py keeps it with the question (last 6 talks), so the next conversation, her next session and what she brings up
  start from there. Her opinion moves only for a reason: "they insist" alone keeps the conclusion and notes the view.
- When you answer a question she just asked you, your answer is tied to that question even if it shares no words with it.
- What's on her mind when she opens a conversation can be a change of mind from a talk, with your latest view.
- The curiosity page shows what was said and how her view changed. Your views stay on this PC; research sessions never get them.
- The state before this is the tag `before-thinking`.

## 21 December 2026: judgement instead of permission

- She no longer asks before steps on the PC. actions.judge() weighs each PowerShell step locally: routine and undoable steps run;
  deleting goes to the Recycle Bin (new "recycle" action), programs are closed politely (new "close" action, they can still ask
  to save), files are written with a backup. Shutting down, restarting and installing run only when your own request asked
  for it; your own (HKCU) settings only when you asked for a setting. Security, services, access rights, the firewall,
  Defender, sending, emptying the Recycle Bin and running fetched code are never run: she gets a reason, takes a safer route
  or tells you in a line what it would take. Nothing she overhears or does on her own counts as your request.
- Project work in a folder you name no longer asks; the folder is copied first, as before.
- The prompt tells her to plan, do, check and report, to fill small gaps sensibly and say so, to try another way when a step
  fails, and never to say something is done unless the results show it.
- Self-development: tested changes under 200 lines to her own files (drawing, room, panels, planner, persona lines, moods,
  chat, curiosity, shared memories) are applied by herself while you're away, under the guard with automatic rollback, and
  told to you. Existing tests can't be weakened. Permissions, safety code, backups and who she is still can't be changed this way.
- Still asks: opening a document that looks private, and a new folder for document search (giving her access to more of your files).
- The state before this is the tag `before-judgement`.

## 21 December 2026: written chat, fewer questions

- Ctrl+Alt+C opens a chat window with history (chat.json, last 300 messages, only on this PC). What you type gets a
  written answer in the same personality, with "say it aloud" if you want sound as well. Claude is told it's a written chat
  (no sound tags, a list or a line of code when it helps) and gets the last few lines when a chat starts again.
- What she says on her own (shares, questions, screen remarks, conversation starters) is also kept in the chat. For 15 minutes
  after you type, or always if "Write to me instead of speaking" is on, it's written there instead of spoken. When you're busy
  typing elsewhere, she may leave a note there quietly instead of waiting for a pause. She doesn't speak up more often.
- Questions that need your yes show Yes and No buttons in the chat. No answer in 3 minutes means no.
- Fewer questions: creating, copying, moving, renaming and writing files run without asking. An overwritten file is first
  copied to backups/files. Deleting, overwriting with PowerShell, installing, downloads, closing programs, system, network and
  security settings, power and sending still need your yes. Nothing on the blocked list ever runs.
- The state before this is the tag `before-written`.

## 21 December 2026: a mind of her own over days

- together.json (together.py) keeps what you two share: the topic of each exchange (a few words Claude adds to its reply),
  topics that come back on 3 or more days, running jokes, and what you talked about last time. She gets it once per conversation.
- Energy and mood differ from day to day: heart.py works out her energy from the day, the hour and her feelings, and picks a
  mood for the day (chatty, focused, dreamy, mischievous or contemplative). It changes how she talks and plays, on screen and in
  chat, and how often she makes remarks of her own. Not how often she speaks overall.
- Her taste doesn't bend to please: a like or a dislike only changes with a reason beyond "the user likes it". Told so in the prompt too.
- When she opens a conversation, the PC chooses what's on her mind (a fresh connection, an idea she had to drop, a hypothesis,
  a running joke) and Claude only words it.
- Research sessions also see her latest findings on unrelated subjects, to look for real links; findings with a link rank higher to share.
- Menu: Own time, What do we share?
- The state before this is the tag `before-mind`.

## 21 December 2026: goodbyes, no fixed quiet hours, small self-upgrades

- Closing the app gets a short goodbye and a hop away from the cursor first, at most about 3 seconds. A second Quit closes at once.
  There is never a question or a dialog in the way.
- No quiet hours unless you switch them on. Late at night she only speaks up when you're at the PC, waits longer, and starts no
  Claude conversations. Windows' Do not disturb, Focus assist and busy states now hold her back, like meetings do.
- She asks your opinion on her own open questions now and then. That's local; only your answer goes to Claude.
- Up to 4 conversation starters a day (was 3).
- Small changes to her looks and movement (drawing, room, panel and text files, under 150 lines, tests passing) she may try out
  herself while you've been away for 15 minutes. Backed up, restarted under guard.py, undone if she doesn't come up, and
  undoable from the menu. Switch: Own time, "Let it try small upgrades to its looks by itself". Everything else still waits for you.
- Every proposal, upgrade, refusal and undo goes into workshop/Development history.md (in the menu too).
- The state before this is the tag `before-companion`.

## 20 December 2026: questions of her own, English first

- She keeps a list of questions (curiosity.json) with what she found, ruled out, still wonders and wants to do next, and goes on from there.
- What to look into is chosen on this PC, from her interest, what paid off before, unfinished business and what the user cares about.
  Questions that mention the user or people they know are never looked up.
- Evidence moves her feelings, and findings can replace earlier ones.
- She tells only what surprised her, in a lull, and leaves more time after a "not now" or silence and less when the user joins in.
- English is her main language, whatever is playing. She answers in Hindi or Marathi when spoken to in it.
- The state before this is the tag `before-curiosity`.

## 20 December 2026: livelier character, fewer tokens

- The user had her character revised: quick, excitable, nosy, teasing, argues with evidence; quiet and plain when something is
  serious. Name, look, voice, values, tastes and memories are unchanged; the earlier wording is kept in identity.json.
- Small talk, first reactions, greetings and remarks about a change of activity are done on this PC, without Claude.
- The instructions for Claude are 40% shorter, and the screen is sent only when it has changed.
- Glances are at most 20 an hour and don't return to the same window for half an hour.
- A question asked while the Claude plan is used up is kept and answered when it's back (not across a restart).
- usage.json counts tokens per day; the list of abilities shows today's.
- The state before this is the tag `before-lively`.

## 20 December 2026: own projects, isolated Python, proposed improvements

- She has projects of her own with goals and progress, and picks what to do with her time by a decision made on this PC.
- Python she writes can be tested in an isolated container without internet or access to the user's files.
- She can design furniture for her room, and walks over to document panels.
- She can improve a copy of her own code; nothing is applied without the user's click, and a failed start is undone.
- A list of abilities, checked live, says what works now and what needs a yes.
- When the Claude plan is used up she waits for the reset and says when that is, instead of trying again and again.
- Backups include her projects. A folder the user said yes to once isn't asked about again.

## 20 December 2026: inner life, keepsakes, continuity, research

- Feelings last, fade and mix (heart.json). They are separate from the mood she shows, and tip what she does in her room.
- She can grow fond of things; a few at most, with a reason, and you can ask her to let go or forget.
- She knows how the last session ended, and says so if a job was cut off.
- Daily backups of memory and character, with a menu to go back. Old entries that make room for new ones are set aside.
- She can look a subject up on the web when you ask, and go on with her own earlier pieces.

## 20 December 2026: lighter when idle, searchable memory, documents

- The avatar draws about 10 frames a second at rest, 30 walking and up to 60 for jumps and expressions.
- The screen and the PC's sound are checked less often when nothing changes.
- The speech model takes half the video memory and gives it back when unused; the voice process stops while you're away.
- The room is shown only while she's in it.
- Memory moved from memory.json to memory.db; each message brings along only the facts that fit it.
- Nothing is said or shown during presentations, and unasked remarks don't repeat.
- Documents: she can search folders you allow and show pages on floating panels. Files are only read.
- Lessons now include what worked, and project work is given them before it starts.
