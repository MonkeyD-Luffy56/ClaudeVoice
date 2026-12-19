"""Devanagari (Hindi, Marathi) to everyday Roman "Hinglish" spelling, for subtitles and the phone.

The voice still gets Devanagari, because Hindi and Marathi voices read Roman letters badly.
This is the casual spelling people type in chats ("nahin", "kya", "karte"), not a formal
transliteration scheme: the inherent "a" is dropped at the ends of words and in the usual
places inside them (karte, not karate).
"""

from __future__ import annotations

import re

_VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai",
           "ओ": "o", "औ": "au", "ऑ": "o", "ॲ": "e", "ऍ": "e"}
_SIGNS = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
          "ॉ": "o", "ॅ": "e", "ॆ": "e", "ॊ": "o"}
_CONS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh",
         "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh",
         "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "ळ": "l",
         "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h", "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "फ़": "f",
         "ड़": "r", "ढ़": "rh", "य़": "y"}
_NUKTA = {"क": "क़", "ख": "ख़", "ग": "ग़", "ज": "ज़", "फ": "फ़", "ड": "ड़", "ढ": "ढ़", "य": "य़"}
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_HALANT, _ANUSVARA, _CHANDRA, _VISARGA, _NUKTA_SIGN = "्", "ं", "ँ", "ः", "़"
# Common words people spell a set way
_WORDS = {"मैं": "main", "हैं": "hain", "नहीं": "nahin", "में": "mein", "यह": "yeh", "वह": "voh", "कहाँ": "kahan",
          "हूँ": "hoon", "हूं": "hoon", "क्या": "kya", "क्यों": "kyon", "अच्छा": "accha", "ठीक": "theek",
          "भी": "bhi", "और": "aur", "आप": "aap", "आज": "aaj", "बहुत": "bahut", "है": "hai", "सच": "sach",
          "आहे": "aahe", "मैंने": "maine", "लिए": "liye", "दिए": "diye", "गए": "gaye", "हुए": "hue", "किए": "kiye", "बात": "baat", "कर": "kar", "यार": "yaar", "वाह": "waah", "हाँ": "haan", "नाही": "naahi", "मला": "mala", "आणि": "aani", "छान": "chhaan", "काय": "kaay"}


def _word(w: str) -> str:
    if w in _WORDS:
        return _WORDS[w]
    # syllables: (consonant cluster or vowel, vowel sound, nasal) ...
    units: list[list] = []  # [roman consonants, vowel or None (= inherent a), explicit vowel?]
    i, n = 0, len(w)
    while i < n:
        c = w[i]
        if i + 1 < n and w[i + 1] == _NUKTA_SIGN and c in _NUKTA:
            c, i = _NUKTA[c], i + 1
        if c in _CONS:
            if i + 1 < n and w[i + 1] == _HALANT:  # part of a cluster: no vowel
                units.append([_CONS[c], "", True])
                i += 2
                continue
            if i + 1 < n and w[i + 1] in _SIGNS:
                units.append([_CONS[c], _SIGNS[w[i + 1]], True])
                i += 2
            else:
                units.append([_CONS[c], "a", False])  # inherent a, may be dropped
                i += 1
        elif c in _VOWELS:
            units.append(["", _VOWELS[c], True])
            i += 1
        elif c in (_ANUSVARA, _CHANDRA):
            if units:
                units[-1].append("n")
            i += 1
        elif c == _VISARGA:
            if units:
                units[-1].append("h")
            i += 1
        else:
            units.append([c, "", True])
            i += 1
    # drop the inherent a: at the end of the word, and between two vowels' consonants (V C a C V)
    if len(units) > 1 and not units[-1][2] and units[-1][1] == "a" and len(units[-1]) == 3:
        units[-1][1] = ""
    for k in range(1, len(units) - 1):
        u, prev, nxt = units[k], units[k - 1], units[k + 1]
        if not u[2] and u[1] == "a" and len(u) == 3 and prev[1] and nxt[0] and nxt[1]:
            u[1] = ""
    out = "".join(u[0] + u[1] + "".join(u[3:]) for u in units)
    return out.replace("chch", "cch")


def romanize(text: str) -> str:
    """Devanagari words to Roman; English and everything else unchanged."""
    if not re.search(r"[ऀ-ॿ]", text):
        return text
    text = text.replace("।", ".").replace("॥", ".").translate(_DIGITS)
    return re.sub(r"[ऀ-ॿ]+", lambda m: _word(m.group()), text)
