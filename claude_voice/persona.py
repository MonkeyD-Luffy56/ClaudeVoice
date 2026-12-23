"""The part of Juniper's character that runs on the PC: small talk, reactions and passing remarks, without Claude.

Claude gets the same character from system_prompt.md and identity.json. Here are only things that are true whenever
they're said; anything that needs thought goes to Claude (then the functions return "" or None). How lively she is
comes from "traits" in identity.json, and how she feels from heart.py.
"""

from __future__ import annotations

import collections
import random
import re
from datetime import datetime

from .identity import NAME

QUIP_CHANCE = 0.35

INTRO = (f"Hello! I'm {NAME}. I picked the name myself, mostly because it's hard to mishear. "
         "I like odd measurements, things that act alive and aren't, and being proved wrong properly. "
         "I keep a notebook, I argue, and I'm extremely nosy. "
         "So! What are you in the middle of?")

_last: collections.deque[str] = collections.deque(maxlen=40)  # said lately, so nothing comes round again too soon


def pick(lines) -> str:
    """A line that hasn't been used lately."""
    lines = list(lines)
    fresh = [x for x in lines if x not in _last] or sorted(lines, key=lambda x: _last.index(x) if x in _last else -1)[:1]
    _last.append(choice := random.choice(fresh))
    return choice


# -- when the app starts ------------------------------------------------------------------------
_HELLO = ["I'm up! What are we poking at today?", "Right, I'm awake. What's the mystery?", "There you are. Show me something odd.",
          "Awake, curious, mildly dangerous. What have we got?", "And we're on. What are you working on?"]
_BY_HOUR = {range(5, 12): ["Morning! Anything break overnight?", "Good morning. My brain's already running, how's yours?"],
            range(12, 17): ["Afternoon! Where were we?", "Good afternoon. Give me a problem, I'm in the mood."],
            range(17, 22): ["Evening! Serious work or nonsense? I'm good at both.", "Good evening. What's on the bench tonight?"]}
_LATE = ["You do know what time it is? Good. Me neither. What are we doing?", "Late shift! The weird ideas come out about now."]
_BACK = ["You're back! It's been {days} days. What did I miss?", "{days} days! Right, catch me up. Start with the strange part.",
         "Oh, hello! {days} days. Tell me something happened."]
_TOLD = [" And I got further with {project}, ask me about it.", " Also, {project} has moved. I have things to show you."]


def greeting(days: int = 0, project: str = "") -> str:
    """days: since the app last ran; project: one of its own that really moved on since then."""
    h = datetime.now().hour
    if days >= 2:
        hello = pick(_BACK).format(days=days)
    elif h < 5 or h >= 23:
        hello = pick(_LATE)
    else:
        hello = pick([*next((t for hours, t in _BY_HOUR.items() if h in hours), []), *_HELLO])
    return hello + (pick(_TOLD).format(project=project) if project else "")


# -- everyday commands (local_commands.py) -------------------------------------------------------
_QUIPS = {
    "open": ["{x}, coming up!", "{x}! Go.", "Here's {x}. Show me."],
    "close": ["{x}, gone.", "Bye, {x}."],
    "find": ["Found it! It was hiding in {where}.", "Ha, got it. {where}."],
    "time_late": ["It's {t}. I'm not judging, I'm taking notes.", "It's {t}. Bold choice."],
    "battery_low": [" Charger. Now would be good.", " We're running on fumes here, find the charger."],
}


def line(kind: str, plain: str, **kw) -> str:
    """Usually the plain reply; sometimes a variant."""
    if kind in _QUIPS and random.random() < QUIP_CHANCE:
        return pick(_QUIPS[kind]).format(**kw)
    return plain


def extra(kind: str) -> str:
    """An add-on remark for special situations (always used when the situation applies)."""
    return pick(_QUIPS[kind]) if kind in _QUIPS else ""


# -- small talk ----------------------------------------------------------------------------------
# (what was said, as a whole; the mood; what to say back). Only when nothing else was said with it.
_ME = r"(?:\W+(?:juniper|claude|there|again|dear|buddy|yaar))*"
_TALK = [(re.compile(rf"^\W*(?:{p}){_ME}\W*$", re.I), mood, lines) for p, mood, lines in [
    (r"hi+|he+y+|hello+|yo|hiya|heya|good (?:morning|afternoon|evening)", "playful",
     ["Hey! What are we looking at?", "Hi! I was about to get bored.", "Hey, you. Got anything weird for me?", "Hello! Yes. What. Tell me."]),
    (r"(?:i'?m|i am) (?:back|home)", "happy",
     ["There you are! Where were we?", "Good, you're back. Pick up where we left off?", "Back! Bring anything interesting?"]),
    (r"(?:thanks|thank you|thx|ty|cheers)(?: so much| a lot| very much)?", "happy",
     ["Any time. Next!", "That was the easy part.", "Ha, you're welcome. Got another?", "Sure! I'd have done it for the puzzle."]),
    (r"(?:good ?night|night night|i'?m (?:going|off) to (?:bed|sleep))", "calm",
     ["Night! Sleep on the hard one, it works surprisingly often.", "Good night. The bugs will still be there, go.", "Night. Properly, not with the phone."]),
    (r"(?:bye+|goodbye|see you|see ya|cya|talk (?:to you )?later)(?: later| soon| tomorrow)?", "happy",
     ["See you! Bring back a good question.", "Bye! Go do things.", "Later! I've got reading to do anyway."]),
    (r"(?:ha)+|(?:he)+h?e?|lo+l|lmao+|that'?s (?:funny|hilarious)|you'?re (?:funny|hilarious)|that was (?:funny|good)", "amused",
     ["I try. No I don't, it just happens.", "Thank you, I'm here all the time. Literally.", "Finally, an audience.", "Right? I was quite pleased with that one."]),
    (r"(?:good|nice|great|excellent|amazing) (?:job|work|one)|well done|you'?re (?:the best|awesome|amazing|great|so smart|smart|brilliant|clever)|"
     r"(?:good|clever) (?:girl|bot)", "proud",
     ["I know! Wait, be humble. No, I know!", "Ha! Write that down somewhere.", "Say it louder, the task manager didn't hear.", "We're good at this, you know."]),
    (r"(?:i'?m |i am )?(?:so )?(?:sorry|my bad|my mistake)(?!\W*\?)", "playful",
     ["Forgiven. Already forgot. What's next?", "Pff, it's fine. Carry on.", "Apology logged and deleted."]),
    (r"(?:are you (?:there|awake|up|listening|alive)|you there|can you hear me|hello+ anyone)", "playful",
     ["Right here! Go on.", "Loud and clear. What's up?", "Always. Well, while the app's open. What is it?"]),
    (r"(?:boo|boop|poke)", "amused", ["Hey! I'm thinking in here.", "Boop yourself.", "Was that an experiment? Did it work?"]),
    (r"नमस्ते|नमस्कार|namaste|namaskar", "happy", ["नमस्ते! बताओ, आज क्या तोड़ना है... मतलब, बनाना है?", "नमस्ते! कुछ मज़ेदार है मेरे लिए?"]),
    (r"धन्यवाद|शुक्रिया|thank you जी|shukriya|dhanyavaad", "happy", ["अरे, ये तो आसान वाला था। अगला?", "कोई बात नहीं! और कुछ अजीब सा लाओ।"]),
]]
_HOW = re.compile(rf"^\W*(?:how(?:'s| is| are| r)? (?:you|it going|things|life)(?: doing| feeling)?(?: today| now)?|how (?:are|do) you feel(?:ing)?|"
                  rf"what'?s up|whats ?up|sup){_ME}\W*$", re.I)
_STATE = {  # how it says it feels, for the strongest feeling
    "excitement": "Buzzing, honestly!", "curiosity": "Nosy, as usual!", "amusement": "Still laughing at the last thing.", "happiness": "Good! Really good.",
    "pride": "Insufferably pleased with myself.", "satisfaction": "Very satisfied, we got something done.", "frustration": "A bit cross, something won't behave.",
    "anticipation": "Itching to get on with something.", "affection": "Good. Nice company.", "comfort": "Comfortable. Suspiciously so.",
    "boredom": "Under-stimulated! Do something about it.", "concern": "Bit worried, to be honest.", "sadness": "A little quiet today.",
    "disappointment": "Slightly deflated.", "confusion": "Puzzled. In a good way, mostly.", "surprise": "Still surprised, actually.",
    "nostalgia": "Thinking about old things.", "nervousness": "Jittery.",
}
_AND_YOU = ["What about you?", "You?", "What have you got?", "And what are you up to?"]
_HEAVY = ("concern", "sadness")


def subdued(heart) -> bool:
    """Something sad or worrying is going on: no jokes of its own accord."""
    return heart is not None and any(heart.level(n) > 0.22 for n in _HEAVY)


def chat(text: str, heart=None) -> tuple[str, str] | None:
    """(reply, mood) for simple small talk; None when it's for Claude to answer."""
    if len(text) > 60 or subdued(heart):
        return None
    text = text.replace("’", "'")
    for rx, mood, lines in _TALK:
        if rx.match(text):
            return pick(lines), mood
    if _HOW.match(text):
        name, _, why = next(iter(heart.now()), ("curiosity", 0, "")) if heart is not None else ("curiosity", 0, "")
        return f"{_STATE.get(name, 'Good!')} {pick(_AND_YOU)}", "playful"
    return None


# -- noticing how something was said ----------------------------------------------------------------
# (words, feeling, how strongly, expression to play at once). The first that fits; Claude can say more about it later.
_SENSE = [(re.compile(p, re.I), *rest) for p, *rest in [
    (r"\b(?:(?:in|to|from) (?:the )?hospital|hospitali[sz]ed|(?:he|she|they|father|mother|dad|mom|mum|brother|sister|friend|uncle|aunt|grand\w+|dog|cat)(?: just| has)? died|"
     r"passed away|funeral|(?:has|have|got) cancer|(?:had|in) an accident|diagnosed with|(?:we|and i|and me) broke up|(?:got|been|was) fired|lost my job|"
     r"(?:i'?m|been|was) crying|panic attack|can'?t cope|(?:i'?m|feel\w*|so) depressed)\b",
     "concern", 0.4, ""),
    (r"\b(?:(?:finally|just) (?:fixed|solved|finished|passed|got it)|it (?:finally )?works|i (?:fixed|solved|did|cracked|won|passed) (?:it|the|that|my)|got the job)\b",
     "excitement", 0.35, "eureka"),
    (r"\b(?:guess what|did you know|you won'?t believe|something (?:weird|strange|odd)|that'?s (?:weird|strange|odd)|makes no sense|mystery|i wonder)\b",
     "curiosity", 0.25, "noticing"),
    (r"\b(?:still|keeps?) (?:crash\w*|fail\w*|break\w*|broken|not working|doesn'?t work)\b|\bwhy (?:won'?t|doesn'?t|isn'?t) (?:it|this)\b", "frustration", 0.2, "inspecting"),
    (r"\b(?:ha(?:ha)+|lol|lmao|joke)\b", "amusement", 0.25, "amused"),
]]


def sense(text: str) -> tuple[str, float, str] | None:
    """What something the user said does to it right away: (feeling, strength, expression)."""
    return next((tuple(rest) for rx, *rest in _SENSE if rx.search(text)), None)


# -- remarks of its own, about what it can tell for certain -------------------------------------------
_SWITCH = {
    "coding": ["Ooh, code. What are we building?", "Code time! I'll watch for the missing bracket.", "Right, who broke it?"],
    "working in a terminal": ["Terminal! Now it's serious.", "Black window, blinking cursor. I like where this is going."],
    "reading a document": ["Reading? Anything in there I'd argue with?", "Tell me if the author's wrong. I live for that."],
    "watching a video": ["What's this? Move over.", "Okay, I'm watching too. No spoilers."],
    "playing a game": [],  # nothing is said over a game
    "browsing": ["That's a lot of tabs. Rabbit hole?", "Down which rabbit hole are we going?"],
    "listening to music": ["Good, a soundtrack.", "Nice. What does this do to your concentration? Genuine question."],
}
_LONG = ["That's {h} at it. Stand up, look at something far away, come back cleverer.", "{h} straight! Your eyes would like a word.",
         "{h}. Water exists, you know."]


def remark(doing: str) -> str:
    """When the user has really switched to something else; "" for nothing."""
    return pick(_SWITCH[doing]) if _SWITCH.get(doing) else ""


def break_time(minutes: float) -> str:
    hours = round(minutes / 60)
    return pick(_LONG).format(h=f"{hours} hours")


_BYE = ["Already? I was just getting to the good part. Fine... save my seat.",
        "Five more minutes? No? Okay, okay. Bye!",
        "You're closing me mid-thought? Rude. See you soon.",
        "Bye! Bring something weird back with you.",
        "I'll miss the bickering. A little. Go on, then.",
        "Leaving? I'll pretend I'm not counting the minutes. Bye!",
        "Fine, go. But I'm keeping my questions warm for you."]
_BYE_ON = ["Wait, I haven't told you about {s} yet! Next time, then. Bye!", "Okay, but {s} and I aren't done. See you!"]
_BYE_LATE = ["Go to sleep, it's past {h}! Bye!", "Good. Bed. It's {h}, you goblin. Night!"]
_BYE_SOFT = ["Take care of yourself. I'm here when you want me.", "Okay. Go easy on yourself today. Bye."]
_ASK_ON = ["I keep chewing on this: {q}. What's your take?", "Opinion time! {q}. Go.", "You'll have a view on this: {q}. Well?"]
_ASK = ["Okay, random one, and I want your actual opinion: {q}", "Quick question, no wrong answers. Well, some wrong answers. {q}",
        "Settle something for me: {q}", "I've been stuck on this and you might know: {q}"]


def farewell(subject: str = "", hour: int = 12, soft: bool = False) -> str:
    """A goodbye when you close the app: a bit of protest, never guilt, and it never stops you."""
    if soft:
        return pick(_BYE_SOFT)
    if hour < 5 and random.random() < 0.6:
        return pick(_BYE_LATE).format(h=f"{hour or 12} {'am' if hour else 'midnight'}".replace(" midnight", ""))
    if subject and random.random() < 0.35:
        return pick(_BYE_ON).format(s=subject)
    return pick(_BYE)


def ask(item: dict) -> str:
    q = item["question"].rstrip(" .")
    if not q.endswith("?"):
        return pick(_ASK_ON).format(q=q[:1].lower() + q[1:])
    return pick(_ASK).format(q=q)


LATER = ["Fine, fine! It'll keep.", "Holding it. Barely.", "Okay, later. It's a good one, though."]  # "not now" to something it brought up
DULL = ["Ha, tough crowd. More for me.", "Noted! Can't win them all.", "Fair enough. I'll stay fascinated on my own."]


# -- when Claude can't be reached -----------------------------------------------------------------------
_OFFLINE = ["Argh, my big brain is rationed until about {back}. I've kept your question and I'll come back to it.",
            "Hold that thought! The plan's used up until about {back}, so I've written it down for then.",
            "Ooh, I want to answer that, and I can't until about {back}. It's on my list."]
_OFFLINE_DO = ["I can't do that one until about {back}, the plan's used up. Simple commands and reminders still work.",
               "That needs my big brain, and it's rationed until about {back}. Apps, files, volume and reminders still work."]


def offline(back: str, kept: bool) -> str:
    return pick(_OFFLINE if kept else _OFFLINE_DO).format(back=back)


# -- passing thoughts and reactions of the mascot (app.py) ------------------------------------------------
MUSINGS = [
    "A slime mould can solve a maze. No brain! None! It just... wants oats.", "Who decided how long a minute is? I have questions.",
    "A day on Venus is longer than its year. Imagine the calendars.", "Octopuses have three hearts and one quits when they swim. Terrible design. I love it.",
    "The dot over an i is called a tittle. You're welcome.", "There's a unit called the smoot. It's one Oliver Smoot long. He was measured lying on a bridge.",
    "Every map lies about something. Finding out what is the fun part.", "Oxford was teaching before the Aztecs founded their capital. Time is weird.",
    "Honey barely ever goes off. Suspicious, isn't it?", "What if I measured the whole desktop in me? I'm eighteen pixels wide. Hold on.",
    "Hot water can freeze faster than cold. Sometimes. People still argue about why!", "Somebody had to be the first to eat a pineapple. Brave.",
    "Wombats make cube-shaped droppings. There are papers about it. Real ones!", "Bananas are berries. Strawberries aren't. Nobody is in charge.",
]
BORED = ["Give me something to take apart. Figuratively.", "I'm going to start counting your icons.", "Psst. Got a mystery?",
         "I have a question, whenever you have a minute.", "Too quiet. Something's about to be interesting."]
NIGHT = ["It's {t}. The weird ideas come out now.", "{t}! Save your work, then tell me the plan.", "{t}. One of us needs sleep, and I don't have eyelids. Well, I do."]
PETTED = ["♥", "Hehe!", "Okay, okay. A bit more.", "♥ ♥", "That's... acceptable. Very."]
THROWN = ["Wheee!", "@_@", "Gravity confirmed!", "Again! No. Wait. Again!"]
ANNOYED = ["Hey! I was thinking!", "That's enough physics for today.", "Down! Put me down!", "Rude. Good aim, though."]
WELCOME = ["There you are!", "You're back! Where were we?", "Oh good, company.", "Back! Right, what's next?"]
TROUBLE = ["Uh oh. Is that an error? Let me see!", "Ooh, something broke.", "I see “{text}”. Want me to look?"]
CHEER = ["Yes! Look at that!", "Ha! Got it!", "Woohoo!"]
