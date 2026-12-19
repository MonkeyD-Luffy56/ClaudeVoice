# "Claude do" — an iPhone Shortcut that works without the PC

Say **"Hey Siri, Claude do"** and then your request. It works on Wi-Fi or mobile data, uses your
Claude Pro login (through the official Claude app's **Ask Claude** action), and can open links and
apps, search, call, text, WhatsApp someone, and set timers.

Needs: iOS 18 or later, the Claude app installed and logged in.
Each request counts toward your Claude Pro usage, and uses whatever model is selected in the Claude app.

---

## How it works

1. You speak. The Shortcut turns your speech into text.
2. It sends the text to Claude with instructions to reply in exactly 4 lines:
   `COMMAND` / `TARGET` / `MESSAGE` / `SPOKEN REPLY`.
3. The Shortcut reads those lines, speaks the reply, and does the action.

---

## Build it (Shortcuts app → **+**)

Name the shortcut **Claude do** (tap the name at the top). Then add these actions in order.
Search for each action by the name in **bold**.

### 1. Listen
- **Dictate Text** — Language: *English (India)*, Stop Listening: *After Pause*.

### 2. The instructions for Claude
- **Text** — paste the prompt from the section [The prompt](#the-prompt) below.
  Where it says `[DICTATED]`, delete that word and insert the *Dictated Text* variable
  (tap the spot, then pick *Dictated Text* above the keyboard).
  Where it says `[DATE]`, insert the *Current Date* variable.

### 3. Ask Claude
- **Ask Claude** (from the Claude app) — input: the *Text* from step 2.
  If it has a *Show When Run* option, turn it off.

### 4. Pull the 4 lines apart
- **Split Text** — input: *Ask Claude*'s result, Separator: *New Lines*.
- **Get Item from List** — *Item At Index* **1**, from *Split Text*.
- **Set Variable** — name it **Command**.
- **Get Item from List** — *Item At Index* **2**, from *Split Text* (tap the list field and pick *Split Text* again).
- **Set Variable** — **Target**.
- **Get Item from List** — index **3**, from *Split Text*.
- **Set Variable** — **Message**.
- **Get Item from List** — index **4**, from *Split Text*.
- **Set Variable** — **Reply**.

### 5. Talk back
- **Speak Text** — *Reply*. (Tap the arrow to pick a voice and speed — that's this Shortcut's voice.)

### 6. Do the action — five separate **If** blocks, one after another (not inside each other)

**Open a link or app**
- **If** *Command* — *contains* — `URL`
  - **Open URLs** — *Target*
- End If

**Call someone**
- **If** *Command* contains `CALL`
  - **Find Contacts** — Filter: *Name contains Target*, Limit: on, Get *1* contact.
  - **Call** — *Contacts* (the result of Find Contacts).
- End If

**Text someone (iMessage / SMS)**
- **If** *Command* contains `MESSAGE`
  - **Find Contacts** — *Name contains Target*, limit 1.
  - **Send Message** — Message: *Message*, Recipients: *Contacts*. Leave *Show When Run* on, so you see it and tap send.
- End If

**WhatsApp someone**
- **If** *Command* contains `WHATSAPP`
  - **Find Contacts** — *Name contains Target*, limit 1.
  - **Get Details of Contacts** — *Phone Numbers*.
  - **Get Item from List** — *First Item*.
  - **Replace Text** — Find `[^0-9]`, Replace with *(empty)*, *Regular Expression* on. (Removes spaces, dashes, +.)
  - **Replace Text** — on the *Updated Text*: Find `^0?(\d{10})$`, Replace with `91$1`, *Regular Expression* on. (Adds India's code to 10-digit numbers.)
  - **URL Encode** — *Message*.
  - **Text** — `whatsapp://send?phone=` then insert *Updated Text* (from the second Replace Text), then `&text=` then insert *URL Encoded Text*.
  - **Open URLs** — that *Text*.
  - WhatsApp opens with the message typed; you tap send.
- End If

**Timer**
- **If** *Command* contains `TIMER`
  - **Start Timer** — *Target* minutes.
- End If

(`ANSWER` needs no block: the answer is already spoken in step 5.)

---

## The prompt

Copy this into the **Text** action in step 2, then swap in the two variables:

```
You are my iPhone assistant: a sharp, dry, analytical AI sidekick. Be brief.
I said: "[DICTATED]"
Now: [DATE]

Reply with EXACTLY 4 lines and nothing else. No markdown, no labels, no blank lines.
Line 1: one word: URL, CALL, MESSAGE, WHATSAPP, TIMER or ANSWER
Line 2: URL -> the full link to open. CALL/MESSAGE/WHATSAPP -> the person's name exactly as I said it. TIMER -> number of minutes only. ANSWER -> -
Line 3: MESSAGE/WHATSAPP -> the message text to send, written as I'd write it. Otherwise -
Line 4: what to say out loud: one short sentence (for ANSWER: up to 3 sentences, still on one line). One dry remark at most.

Links to use:
Google search: https://www.google.com/search?q=WORDS
YouTube search: https://www.youtube.com/results?search_query=WORDS
Spotify search: https://open.spotify.com/search/WORDS
Directions / places: https://maps.apple.com/?q=PLACE
Websites: the full https:// address
Apps: instagram:// , youtube:// , spotify:// , whatsapp:// , twitter:// , mailto: , tel: , music:// , photos-redirect:// , calshow://
Put + between words in search links.
If you can't do it, use ANSWER and say so.
```

---

## Start it faster

- **Siri:** "Hey Siri, Claude do" → wait for the listen tone → speak.
  (Don't name it just "Claude": the Claude app already uses "Ask Claude".)
- **Back Tap:** Settings → Accessibility → Touch → Back Tap → Double Tap → *Claude do*.
  Then double-tap the back of the phone.
- **Action Button** (iPhone 15 Pro and later): Settings → Action Button → Shortcut → *Claude do*.
- **Home Screen:** in Shortcuts, long-press *Claude do* → Share → Add to Home Screen.

---

## Try these

| Say | What happens |
|---|---|
| "open YouTube" | YouTube app opens |
| "play lo-fi on Spotify" | Spotify search opens |
| "WhatsApp Mom I'll be late" | WhatsApp opens to Mom with the message typed |
| "text Rahul on my way" | Messages opens with it typed |
| "call Dad" | Calls Dad |
| "timer for 10 minutes" | Starts a 10-minute timer |
| "directions to the nearest petrol pump" | Apple Maps search |
| "how many grams is a cup of rice" | Spoken answer |

## If something goes wrong

- **It says nothing / does nothing:** run it from the Shortcuts app and watch which step fails.
  Most often Claude added an extra line; the prompt's "EXACTLY 4 lines" usually prevents that.
- **Wrong contact:** names are matched with *contains*, so "Mom" also matches "Mommy". Use a more exact name.
- **WhatsApp number wrong:** check the contact has a phone number saved; non-Indian numbers need the + code saved in the contact.
- **First run asks permissions** (Contacts, Claude, WhatsApp): tap *Always Allow*.
- **Limits:** iOS doesn't let a Shortcut close other apps, read your screen, or press Send for you.
  There's no mascot here — the mascot lives in the PC version and the phone web app.
