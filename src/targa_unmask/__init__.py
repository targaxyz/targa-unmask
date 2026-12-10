"""Undo the text tricks that hide words from spam filters.

Spammers write "ｆｒｅｅ", "f r e e", "fr​ee" (with a zero-width space),
"frее" (with Cyrillic "е") or "fr33" so a keyword filter does not see "free".
:func:`unmask` turns all of these back into plain text for matching,
:func:`contains` looks for words in it, and :func:`tricks` says which tricks
were used.
"""

from __future__ import annotations

import json
import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterable
from functools import lru_cache
from importlib import resources

__all__ = ["unmask", "contains", "tricks", "TRICKS", "UNICODE_VERSION"]

__version__ = "0.1.1"

TRICKS = ("invisible", "styled", "spaced", "mixed_script", "leet")
"""Names :func:`tricks` can return."""


# --- data -------------------------------------------------------------------


@lru_cache(maxsize=None)
def _data() -> dict:
    text = resources.files("targa_unmask").joinpath("data.json").read_text(encoding="utf-8")
    return json.loads(text)


UNICODE_VERSION: str = _data()["unicode"]
"""Unicode version of the bundled script and confusables data."""


class _Ranges:
    def __init__(self, packed: str, value=lambda v: True) -> None:
        self._lo: list[int] = []
        self._hi: list[int] = []
        self._v: list = []
        for entry in packed.split(","):
            span, _, v = entry.partition(":")
            lo, _, hi = span.partition("-")
            self._lo.append(int(lo, 16))
            self._hi.append(int(hi or lo, 16))
            self._v.append(value(v))

    def get(self, cp: int):
        i = bisect_right(self._lo, cp) - 1
        if i >= 0 and cp <= self._hi[i]:
            return self._v[i]
        return None


def _char_map(packed: str) -> dict[str, str]:
    out = {}
    for entry in packed.split(","):
        src, dst = entry.split(":")
        out[chr(int(src, 16))] = chr(int(dst, 16))
    return out


@lru_cache(maxsize=None)
def _scripts() -> _Ranges:
    names = _data()["script_names"]
    return _Ranges(_data()["scripts"], lambda v: names[int(v, 16)])


@lru_cache(maxsize=None)
def _ignorable() -> _Ranges:
    return _Ranges(_data()["ignorable"])


@lru_cache(maxsize=None)
def _protos() -> dict[str, str]:
    """Letter of a look-alike alphabet -> its UTS #39 prototype ("а" -> "a")."""
    return _char_map(_data()["protos"])


@lru_cache(maxsize=None)
def _small_caps() -> dict[str, str]:
    return _char_map(_data()["small_caps"])


def _script(ch: str) -> str:
    if not ch:  # no base letter yet: text that starts with a combining mark
        return "Unknown"
    return _scripts().get(ord(ch)) or "Unknown"


_LOOKALIKE = tuple(_data()["lookalike_scripts"])
_LOOKALIKE_SET = frozenset(_LOOKALIKE)


@lru_cache(maxsize=None)
def _latin_letter() -> dict[str, str]:
    """Lower-case letters of any look-alike alphabet that read as one plain Latin letter."""
    out = {}
    for src, proto in _protos().items():
        if "a" <= proto.lower() <= "z" and src == src.lower():
            out[src] = proto.lower()
    out.update(_small_caps())
    return out


@lru_cache(maxsize=None)
def _by_proto() -> dict[tuple[str, str], str]:
    """(prototype, script) -> the lower-case letter of that script drawn that way."""
    out: dict[tuple[str, str], str] = {}
    pairs = list(_protos().items())
    pairs += [(p, p) for p in set(_protos().values())]
    for src, proto in sorted(pairs, key=lambda p: ord(p[0])):
        if src != src.lower():
            continue
        key = (proto.lower(), _script(src))
        out.setdefault(key, src)
    return out


# --- step 1: invisible characters -------------------------------------------

_ZWNJ, _ZWJ = "‌", "‍"

# Scripts whose ordinary spelling puts a zero-width (non-)joiner inside words:
# Persian, Urdu and the Indic scripts, among others. Removing it there is
# harmless for matching, but it is not a trick, so tricks() does not count it.
_JOINER_SCRIPTS = frozenset(
    {
        "Arabic", "Syriac", "Thaana", "Nko", "Mongolian", "Devanagari", "Bengali",
        "Gurmukhi", "Gujarati", "Oriya", "Tamil", "Telugu", "Kannada", "Malayalam",
        "Sinhala", "Khmer", "Myanmar", "Tibetan",
    }
)

# Characters that render as blank space without being whitespace.
_BLANKS = {"⠀": " "}  # BRAILLE PATTERN BLANK


def _is_ignorable(ch: str) -> bool:
    return _ignorable().get(ord(ch)) is True


def _is_emoji(ch: str) -> bool:
    return unicodedata.category(ch) == "So" or 0x1F3FB <= ord(ch) <= 0x1F3FF


def _base_before(text: str, i: int) -> str:
    """The character before position ``i``, skipping combining marks and ignorables."""
    j = i - 1
    while j >= 0 and (unicodedata.category(text[j]) in ("Mn", "Mc", "Me") or _is_ignorable(text[j])):
        j -= 1
    return text[j] if j >= 0 else ""


def _legitimate_joiner(text: str, i: int) -> bool:
    """A ZWNJ/ZWJ that ordinary writing or an emoji sequence puts there."""
    prev = _base_before(text, i)
    nxt = text[i + 1] if i + 1 < len(text) else ""
    if text[i] == _ZWJ and prev and nxt and _is_emoji(prev) and _is_emoji(nxt):
        return True
    if prev and _script(prev) in _JOINER_SCRIPTS:
        return not (nxt.isalpha() and _script(nxt) not in _JOINER_SCRIPTS)
    return False


def _strip_invisible(text: str) -> tuple[str, bool]:
    out = []
    tricked = False
    for i, ch in enumerate(text):
        if ch in _BLANKS:
            out.append(_BLANKS[ch])
        elif _is_ignorable(ch):
            if ch in (_ZWNJ, _ZWJ) and _legitimate_joiner(text, i):
                continue
            # Variation selectors only pick an emoji or text form.
            if not (0xFE00 <= ord(ch) <= 0xFE0F or 0xE0100 <= ord(ch) <= 0xE01EF):
                tricked = True
        else:
            out.append(ch)
    return "".join(out), tricked


# --- step 2: styled letters --------------------------------------------------

# Enclosed letters that NFKC leaves alone or turns into "(a)".
_ENCLOSED = [
    (0x249C, 0x24B5, "a"),  # parenthesized small a-z: NFKC gives "(a)"
    (0x1F110, 0x1F129, "A"),  # parenthesized capital A-Z
    (0x1F150, 0x1F169, "A"),  # negative circled A-Z
    (0x1F170, 0x1F189, "A"),  # negative squared A-Z
]
_REGIONAL = (0x1F1E6, 0x1F1FF)  # regional indicator symbols A-Z, used for flags
_RUN_OF_REGIONAL = re.compile("[\U0001F1E6-\U0001F1FF]{3,}")
_NOT_STYLED = frozenset("ªº")  # Spanish and Portuguese ordinals: 1ª, 2º


def _enclosed(ch: str) -> str | None:
    cp = ord(ch)
    for lo, hi, first in _ENCLOSED:
        if lo <= cp <= hi:
            return chr(ord(first) + cp - lo)
    return None


def _letters_from_flags(m: re.Match) -> str:
    return "".join(chr(ord("A") + ord(ch) - _REGIONAL[0]) for ch in m.group())


def _plain_letters(text: str) -> tuple[str, bool]:
    """Fullwidth, mathematical, circled, squared and other styled letters -> plain."""
    tricked = False
    text, n = _RUN_OF_REGIONAL.subn(_letters_from_flags, text)
    tricked |= n > 0
    out = []
    for ch in text:
        plain = _enclosed(ch)
        if plain is None:
            plain = unicodedata.normalize("NFKC", ch)
            if ch in _NOT_STYLED:
                plain = ch
        if plain != ch and len(plain) == 1 and plain.isascii() and plain.isalnum() and not ch.isascii():
            if plain.isalpha() or unicodedata.category(ch) == "Nd":
                tricked = True
        out.append(plain)
    return unicodedata.normalize("NFKC", "".join(out)), tricked


def _lower(text: str) -> str:
    # Greek final sigma: lower-case it the same way everywhere.
    return text.lower().replace("ς", "σ")


def _latin_lookalikes(text: str) -> tuple[str, bool]:
    """Small capitals and IPA letters that pass for plain Latin ones: "ᴀ", "ɑ"."""
    table = _latin_letter()
    out = []
    tricked = False
    for ch in text:
        if ord(ch) >= 0x250 and _script(ch) == "Latin" and ch in table:
            out.append(table[ch])
            tricked = True
        else:
            out.append(ch)
    return "".join(out), tricked


def _strip_accents(text: str) -> tuple[str, bool]:
    """Drop marks on Latin letters ("frée", "z̶a̶l̶g̶o̶"); keep them in other scripts.

    Reports a trick when a letter carries an overlay (strike-through) or a stack
    of three or more marks, which no ordinary spelling uses.
    """
    out = []
    base = ""
    stack = 0
    tricked = False
    for ch in unicodedata.normalize("NFD", text):
        cat = unicodedata.category(ch)
        if cat in ("Mn", "Me"):
            stack += 1
            if 0x334 <= ord(ch) <= 0x338 or stack >= 3:
                tricked = True
            if cat == "Me" or _script(base) in ("Latin", "Common", "Unknown"):
                continue
        else:
            base = ch
            stack = 0
        out.append(ch)
    return unicodedata.normalize("NFC", "".join(out)), tricked


# --- step 3: spaced-out letters ----------------------------------------------

_W = r"[^\W_]"
_SPACED = re.compile(rf"(?<!{_W})({_W})([ .\-_*·•|/\\~+]{{1,3}}){_W}(?:\2{_W})+(?!{_W})")


def _join(m: re.Match) -> str:
    chars = m.group()[:: len(m.group(2)) + 1]
    if sum(ch.isalpha() for ch in chars) < 2:
        return m.group()
    return chars


def _join_spaced(text: str) -> tuple[str, bool]:
    joined = _SPACED.sub(_join, text)
    return joined, joined != text


# --- step 4: mixed alphabets inside one word ---------------------------------

_WORD = re.compile(rf"{_W}+")


def _fold_word(word: str) -> str:
    counts: dict[str, int] = {}
    for ch in word:
        sc = _script(ch)
        if sc in _LOOKALIKE_SET and ch.isalpha():
            counts[sc] = counts.get(sc, 0) + 1
    if len(counts) < 2:
        return word
    target = max(_LOOKALIKE, key=lambda sc: (counts.get(sc, 0), -_LOOKALIKE.index(sc)))
    protos = _protos()
    by_proto = _by_proto()
    out = []
    for ch in word:
        sc = _script(ch)
        if sc in _LOOKALIKE_SET and sc != target and ch.isalpha():
            proto = protos.get(ch, ch)
            if target == "Latin":
                repl = _latin_letter().get(ch)
            else:
                repl = by_proto.get((proto.lower(), target))
            ch = repl or ch
        out.append(ch)
    return "".join(out)


def _fold_mixed(text: str) -> tuple[str, bool]:
    folded = _WORD.sub(lambda m: _fold_word(m.group()), text)
    return folded, folded != text


# --- step 5: leetspeak -------------------------------------------------------

_LEET = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "9": "g",
         "@": "a", "$": "s", "!": "i", "|": "l", "€": "e"}  # fmt: skip
_LEET_SYMBOLS = frozenset("@$!|")  # punctuation too, so only read inside a word
_LEET_TOKEN = re.compile(r"(?:[^\W_]|[@$!|€])+")
_LEET_INSIDE = re.compile(r"[^\W\d_][013457890@$!|€]+(?=[^\W\d_])")

# For contains(): what may stand in for each letter.
_STAND_INS = {"a": "4@", "b": "8", "e": "3€", "g": "9", "i": "1!|", "l": "1|", "o": "0", "s": "5$", "t": "7+"}


def _unleet_token(m: re.Match) -> str:
    tok = m.group()
    if not any(ch.isalpha() for ch in tok):
        return tok
    out = []
    for i, ch in enumerate(tok):
        if ch in _LEET_SYMBOLS and not (0 < i < len(tok) - 1):
            out.append(ch)
        else:
            out.append(_LEET.get(ch, ch))
    return "".join(out)


def _unleet(text: str) -> str:
    return _LEET_TOKEN.sub(_unleet_token, text)


# --- public API --------------------------------------------------------------

_SPACES = re.compile(r"\s+")


def _steps(text: str, *, accents: bool, lower: bool) -> tuple[str, set[str]]:
    found: set[str] = set()
    text, t = _strip_invisible(text)
    if t:
        found.add("invisible")
    text, t = _plain_letters(text)
    if t:
        found.add("styled")
    if lower:
        text = _lower(text)
    text, t = _latin_lookalikes(text)
    if t:
        found.add("styled")
    stripped, t = _strip_accents(text)
    if t:
        found.add("styled")
    if accents:
        text = stripped
    text, t = _join_spaced(text)
    if t:
        found.add("spaced")
    if lower:
        text, t = _fold_mixed(text)
        if t:
            found.add("mixed_script")
    return text, found


def unmask(text: str, *, leet: bool = False, accents: bool = True, lower: bool = True) -> str:
    """Plain text for matching, with the tricks that hide words undone.

    In order: invisible characters (zero-width spaces, soft hyphens, bidi
    controls) are removed; fullwidth, mathematical, circled, squared and other
    styled letters become plain ones; the text is lower-cased; accents on Latin
    letters are dropped; letters spaced out with the same separator
    ("f r e e", "f.r.e.e") are joined; inside one word that mixes look-alike
    alphabets, the odd letters are folded into the word's main alphabet
    ("frее" with Cyrillic "е" becomes "free"); runs of whitespace become one
    space.

    With ``leet=True`` digits and symbols inside words are read as letters
    ("fr33" -> "free"). It is off by default because it also changes ordinary
    words with digits ("covid19" -> "covidig"); :func:`contains` handles leet
    without it. ``accents=False`` keeps accents; ``lower=False`` keeps case
    and skips the alphabet folding, which works on lower-case letters.

    The result is for matching, not for display.
    """
    text, _ = _steps(text, accents=accents, lower=lower)
    if leet:
        text = _unleet(text)
    return _SPACES.sub(" ", text).strip()


def tricks(text: str) -> set[str]:
    """Which of the tricks in :data:`TRICKS` ``text`` uses.

    "invisible": zero-width or other invisible characters, except joiners that
    Persian, Hindi and similar scripts or emoji sequences need. "styled":
    fullwidth, mathematical, enclosed, small-capital or emoji letters.
    "spaced": a word spelled out letter by letter. "mixed_script": a word that
    mixes look-alike alphabets, such as Latin and Cyrillic. "leet": digits or
    symbols standing in for letters between two letters ("fr33dom", "b1tc0in").
    """
    text, found = _steps(text, accents=True, lower=True)
    if _LEET_INSIDE.search(text):
        found.add("leet")
    return found


@lru_cache(maxsize=4096)
def _pattern(word: str) -> re.Pattern | None:
    key = unmask(word)
    if not key:
        return None
    by_letter: dict[str, set[str]] = {}
    for src, latin in _latin_letter().items():
        by_letter.setdefault(latin, set()).add(src)
    parts = []
    for ch in key:
        if ch == " ":
            parts.append(r"[\W_]*")
            continue
        options = {ch} | set(_STAND_INS.get(ch, "")) | by_letter.get(ch, set())
        parts.append("[" + "".join(re.escape(o) for o in sorted(options)) + "]")
    return re.compile(rf"(?<!{_W})" + "".join(parts) + rf"(?!{_W})")


def contains(text: str, words: Iterable[str]) -> list[str]:
    """The ``words`` (or phrases) found in ``text`` once its tricks are undone.

    Matches whole words, ignoring case, accents, invisible characters, styled
    and spaced-out letters, look-alike letters from other alphabets and
    leetspeak ("fr33", "fr€€"). Words of a phrase may be joined or separated
    by anything that is not a letter. Returns the words found, as you passed
    them, in your order.
    """
    plain = unmask(text)
    found = []
    for word in words:
        pattern = _pattern(word)
        if pattern is not None and pattern.search(plain):
            found.append(word)
    return found
