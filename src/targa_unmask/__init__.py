"""Undo the text tricks that hide words from spam filters.

Spammers write "ｆｒｅｅ", "f r e e", "fr​ee" (with a zero-width space),
"frее" (with Cyrillic "е") or "fr33" so a keyword filter does not see "free".
:func:`unmask` turns all of these back into plain text for matching,
:func:`contains` looks for words in it, and :func:`tricks` says which tricks
were used. :func:`unmask_mapped` returns the same text with a map back to the
original, and :func:`findings` lists each disguised word with its place, a
confidence and the reasons, as :class:`targa_finding.Finding` objects.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any

from targa_finding import Confidence, Finding, Kind, Reason, Span

from ._mapped import legitimate_joiner
from ._tables import (
    UNICODE_VERSION,
    _LOOKALIKE,
    _LOOKALIKE_SET,
    _by_proto,
    _is_ignorable,
    _latin_letter,
    _protos,
    _script,
)

__all__ = [
    "unmask",
    "unmask_mapped",
    "findings",
    "findings_with",
    "contains",
    "tricks",
    "Options",
    "Unmasked",
    "TRICKS",
    "UNICODE_VERSION",
    "Finding",
    "Kind",
    "Confidence",
    "Span",
    "Reason",
]

__version__ = "0.2.0"

TRICKS = ("invisible", "styled", "spaced", "mixed_script", "leet")
"""Names :func:`tricks` can return."""


# --- step 1: invisible characters -------------------------------------------

_ZWNJ, _ZWJ = "\u200c", "\u200d"

# Characters that render as blank space without being whitespace.
_BLANKS = {"⠀": " "}  # BRAILLE PATTERN BLANK


def _strip_invisible(text: str) -> tuple[str, bool]:
    out = []
    tricked = False
    base: str | None = None  # last character that is neither a mark nor ignorable
    n = len(text)
    for i, ch in enumerate(text):
        if ch in _BLANKS:
            out.append(_BLANKS[ch])
            base = ch
        elif _is_ignorable(ch):
            if ch in (_ZWNJ, _ZWJ) and legitimate_joiner(ch, base, text[i + 1] if i + 1 < n else None):
                continue
            # Variation selectors only pick an emoji or text form.
            if not (0xFE00 <= ord(ch) <= 0xFE0F or 0xE0100 <= ord(ch) <= 0xE01EF):
                tricked = True
        else:
            out.append(ch)
            if unicodedata.category(ch) not in ("Mn", "Mc", "Me"):
                base = ch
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


@dataclass(frozen=True)
class Options:
    """What :func:`unmask`, :func:`unmask_mapped` and :func:`findings_with` do
    beyond their fixed steps.

    The default reads leetspeak as written, drops accents and lower-cases. The
    switches added in 0.2 (``split_letters``, ``tags``, ``emoji_letters``,
    ``leet_in_context``, ``strike_through``) are off by default, so
    :func:`unmask` gives the answers it always gave; :meth:`Options.thorough`
    turns them all on and is what :func:`findings` uses.
    """

    #: Read digits and symbols inside words as letters ("fr33" becomes "free").
    #: Also changes ordinary words with digits ("covid19" becomes "covidig").
    leet: bool = False
    #: Drop accents and other marks on Latin letters ("frée" becomes "free").
    accents: bool = True
    #: Lower-case the text and fold mixed alphabets.
    lower: bool = True
    #: Join letters split by any mix of separators ("f.r-e_e", one letter per
    #: line), with care for ordinary text: four or more single letters or
    #: digits, at least half of them letters; lists ("a b c d"), stutters,
    #: initials, abbreviations ("U.S.A.", "J. R. R. Tolkien") and arithmetic
    #: ("a*x+b*y") stay apart.
    split_letters: bool = False
    #: Decode text hidden in Unicode tag characters (U+E0020 to U+E007E)
    #: instead of dropping it. The tags of a subdivision flag stay a flag.
    tags: bool = False
    #: Read more emoji and enclosed characters as letters: a lone regional
    #: indicator, squared words (🆓 is "free"), circled digits (❶ is "1"), and
    #: ⭕ ❌ 💲 © ® between two letters.
    emoji_letters: bool = False
    #: Read leetspeak only where the context shows it ("b1tc0in", "fr33");
    #: numbers, prices, versions, "covid19", "mp3", hexadecimal, mixed case,
    #: links and a short list of everyday names stay as written. ``leet``
    #: wins when both are on.
    leet_in_context: bool = False
    #: Drop a strike-through or other overlay mark (U+0334 to U+0338) on
    #: letters of every script, not only Latin ones. Needs ``accents``.
    strike_through: bool = False

    @classmethod
    def thorough(cls) -> Options:
        """The defaults plus every switch that widens coverage:
        ``split_letters``, ``tags``, ``emoji_letters``, ``leet_in_context``
        and ``strike_through``. This is what :func:`findings` uses."""
        return cls(split_letters=True, tags=True, emoji_letters=True, leet_in_context=True, strike_through=True)

    def replace(self, **changes: Any) -> Options:
        """The same options with some switches changed:
        ``Options.thorough().replace(lower=False)``."""
        return replace(self, **changes)

    def _is_original(self) -> bool:
        return not (self.split_letters or self.tags or self.emoji_letters or self.leet_in_context or self.strike_through)


class Unmasked:
    """Unmasked text together with a map back to the original, as returned by
    :func:`unmask_mapped`.

    Run your own matcher on :attr:`text`, then ask :meth:`original_span` where
    a match sits in what the person actually wrote.
    """

    __slots__ = ("text", "original", "_map", "_offsets")

    def __init__(self, original: str, cells: list[Any]) -> None:
        #: The unmasked text: the same string :func:`unmask` returns for the
        #: same options. The map belongs to this exact string.
        self.text: str = "".join(cell.c for cell in cells)
        #: The text that was unmasked.
        self.original: str = original
        self._map: list[tuple[int, int]] = [(cell.start, cell.end) for cell in cells]
        self._offsets: Any = None

    def original_span(self, start: int, end: int) -> Span:
        """Where ``self.text[start:end]`` came from in the original, as a
        :class:`targa_finding.Span` of the original text.

        ``start`` and ``end`` are code-point offsets of :attr:`text`, as
        Python indexes it. The span starts at the first original character
        behind the range and ends after the last one, so it also covers what
        was removed between them: separators inside a spaced-out word,
        zero-width characters, strike-through marks. A range past the end is
        cut short; an empty range gives an empty span at the matching place.
        One character of the original may become several ("ﬁ" becomes "fi")
        and several may become one; either way the span covers every original
        character involved. Never raises.
        """
        if self._offsets is None:
            from ._findings import Offsets

            self._offsets = Offsets(self.original)
        n = len(self._map)
        start = min(max(start, 0), n)
        end = max(min(end, n), start)
        if start == end:
            if start < n:
                at = self._map[start][0]
            else:
                at = self._map[-1][1] if self._map else 0
            return self._offsets.span(at, at)
        chars = self._map[start:end]
        lo = min(c[0] for c in chars)
        hi = max(c[1] for c in chars)
        return self._offsets.span(lo, max(lo, hi))

    def __repr__(self) -> str:
        return f"Unmasked(text={self.text!r})"


def _options(options: Options | None, leet: bool, accents: bool, lower: bool) -> Options:
    if options is None:
        return Options(leet=leet, accents=accents, lower=lower)
    if not isinstance(options, Options):
        raise TypeError(f"options must be targa_unmask.Options, not {type(options).__name__}")
    return options


def unmask(
    text: str,
    options: Options | None = None,
    *,
    leet: bool = False,
    accents: bool = True,
    lower: bool = True,
) -> str:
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

    Pass an :class:`Options` instead of the keywords for the wider switches
    (``Options.thorough()``); when ``options`` is given the keywords are
    ignored.

    The result is for matching, not for display.
    """
    opts = _options(options, leet, accents, lower)
    if not opts._is_original():
        return unmask_mapped(text, opts).text
    text, _ = _steps(text, accents=opts.accents, lower=opts.lower)
    if opts.leet:
        text = _unleet(text)
    return _SPACES.sub(" ", text).strip()


def unmask_mapped(text: str, options: Options | None = None) -> Unmasked:
    """:func:`unmask`, with a map from the unmasked text back to the original.

    ``Unmasked.text`` is exactly what :func:`unmask` returns for the same text
    and options, and ``Unmasked.original_span(start, end)`` turns a range of it
    into the :class:`targa_finding.Span` of ``text`` it came from::

        u = unmask_mapped("Get ｆ.ｒ.ｅ.ｅ coins")
        at = u.text.index("free")
        span = u.original_span(at, at + 4)   # "ｆ.ｒ.ｅ.ｅ" in the original

    Takes time linear in the length of the text.
    """
    from ._mapped import trace

    cells, _ = trace(text, _options(options, False, True, True))
    return Unmasked(text, cells)


def findings(text: str) -> list[Finding]:
    """Every disguised word in ``text``: what it reads as, where it is, how sure
    the tool is and why. The same as ``findings_with(text, Options.thorough())``.

    Each :class:`targa_finding.Finding` has ``kind`` ``Kind.DISGUISE``; a
    ``label`` naming the trick (``"invisible"``, ``"styled"``, ``"spaced"``,
    ``"mixed_script"``, ``"leet"``, or ``"tags"`` for text hidden in Unicode
    tag characters; when a word uses several, the one the tool is surest of);
    a ``value``, the plain word as it stands in the unmasked text (empty for
    invisible characters between words); a ``span`` over the original word,
    separators and invisible characters included; a ``confidence``; and
    ``reasons`` with stable codes. Findings come in the order of their
    position in ``text``.
    """
    return findings_with(text, Options.thorough())


def findings_with(text: str, options: Options) -> list[Finding]:
    """:func:`findings` for your own :class:`Options`: what :func:`unmask`
    undoes with these options, word by word. A trick the options leave alone is
    not reported."""
    from ._findings import findings as _run

    return _run(text, _options(options, False, True, True))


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
