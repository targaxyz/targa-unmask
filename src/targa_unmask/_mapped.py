"""The steps of ``unmask`` once more, remembering where each character came from.

The fast path behind ``unmask`` with the original options lives in
``__init__``. This module walks the same steps over cells (a character, the
code points of the original it stands for, and what was done to it), which is
what ``unmask_mapped`` and ``findings`` need. It also holds the wider rules
behind the newer options. With the original options both paths give the same
text; the tests compare them.

It is a port of ``mapped.rs`` in the Rust crate targa-unmask; offsets here are
code points of the original text where Rust counts bytes.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache
from typing import TYPE_CHECKING, Iterable

from ._tables import _JOINER_SCRIPTS, _LOOKALIKE, _by_proto, _is_emoji, _is_ignorable, _latin_letter, _protos, _script

if TYPE_CHECKING:
    from . import Options

# --- what was done to a character ---------------------------------------------

WIDE = 1  # fullwidth form
FONT = 1 << 1  # mathematical, superscript or other letter-like form
ENCLOSED = 1 << 2  # circled, squared, parenthesized, regional-indicator or emoji letter
SMALL_CAP = 1 << 3  # Latin small capital
ODD_LATIN = 1 << 4  # phonetic or other Latin-script letter that passes for a plain one
OVERLAY = 1 << 5  # carried a strike-through or other overlay mark
STACK = 1 << 6  # carried a stack of three or more marks
SPACED = 1 << 7  # one letter of a word spelled out letter by letter
MIXED = 1 << 8  # folded from another alphabet into the word's main one
LEET = 1 << 9  # a digit or symbol read as a letter
LEET_STRONG = 1 << 10  # ... in a word with three or more such places that reads like a word
TAG = 1 << 11  # decoded from an invisible tag character
UPPER = 1 << 12  # was an upper-case letter

STYLED = WIDE | FONT | ENCLOSED | SMALL_CAP | ODD_LATIN | OVERLAY | STACK
TRICKS = STYLED | SPACED | MIXED | LEET


class Cell:
    """One character of the text being unmasked."""

    __slots__ = ("c", "start", "end", "flags")

    def __init__(self, c: str, start: int, end: int, flags: int = 0) -> None:
        self.c = c
        #: The code points of the original text it stands for: ``start:end``.
        self.start = start
        self.end = end
        self.flags = flags

    def with_(self, c: str) -> Cell:
        return Cell(c, self.start, self.end, self.flags)

    def flagged(self, flags: int) -> Cell:
        return Cell(self.c, self.start, self.end, self.flags | flags)

    def before(self) -> Cell:
        """A character added before this one: it stands for nothing."""
        return Cell(self.c, self.start, self.start, self.flags)

    def after(self) -> Cell:
        """A character added after this one."""
        return Cell(self.c, self.end, self.end, self.flags)

    def absorb(self, other: Cell) -> None:
        self.cover(other)
        self.flags |= other.flags

    def cover(self, other: Cell) -> None:
        if other.start < self.start:
            self.start = other.start
        if other.end > self.end:
            self.end = other.end

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Cell({self.c!r}, {self.start}, {self.end}, {self.flags:#x})"


class Removed:
    """An invisible character that was taken out and is not ordinary writing."""

    __slots__ = ("at", "c")

    def __init__(self, at: int, c: str) -> None:
        self.at = at  # its code point in the original text
        self.c = c


# --- character classes (as the Rust crate and Python's re see them) -----------


def is_alpha(c: str) -> bool:
    """A letter (L*): Python's ``str.isalpha``."""
    if c < "\x80":
        return c.isalpha()
    return unicodedata.category(c)[0] == "L"


def is_alnum(c: str) -> bool:
    """A letter or a number (L*, Nd, Nl, No): Python's ``[^\\W_]``."""
    if c < "\x80":
        return c.isalnum()
    cat = unicodedata.category(c)
    return cat[0] == "L" or cat in ("Nd", "Nl", "No")


def is_decimal(c: str) -> bool:
    return unicodedata.category(c) == "Nd"


def is_mark(c: str) -> bool:
    return unicodedata.category(c) in ("Mn", "Mc", "Me")


def is_nonspacing_or_enclosing(c: str) -> bool:
    return unicodedata.category(c) in ("Mn", "Me")


def is_enclosing(c: str) -> bool:
    return unicodedata.category(c) == "Me"


def is_space(c: str) -> bool:
    return c.isspace()


def script_of(c: str | None) -> str:
    return "Unknown" if c is None else _script(c)


def latin_letter(c: str) -> str | None:
    return _latin_letter().get(c)


def lower_one(c: str) -> str:
    low = c.lower()
    return low if len(low) == 1 else c


def letter_in_script(c: str, target: str) -> str | None:
    proto = lower_one(_protos().get(c, c))
    return _by_proto().get((proto, target))


@lru_cache(maxsize=4096)
def _nfd(c: str) -> str:
    return unicodedata.normalize("NFD", c)


@lru_cache(maxsize=4096)
def _nfkd(c: str) -> str:
    return unicodedata.normalize("NFKD", c)


@lru_cache(maxsize=4096)
def _nfkc(c: str) -> str:
    return unicodedata.normalize("NFKC", c)


@lru_cache(maxsize=8192)
def _compose(a: str, b: str) -> str | None:
    """The primary composite of ``a`` and ``b``, if there is one."""
    composed = unicodedata.normalize("NFC", a + b)
    return composed if len(composed) == 1 else None


_ccc = unicodedata.combining

# --- step 1: invisible characters -------------------------------------------

ZWNJ, ZWJ = "‌", "‍"
BRAILLE_BLANK = "⠀"
CANCEL_TAG = "\U000e007f"
BLACK_FLAG = "\U0001f3f4"


def legitimate_joiner(joiner: str, prev: str | None, nxt: str | None) -> bool:
    """A ZWNJ/ZWJ that ordinary writing or an emoji sequence puts there. ``prev``
    is the character before it, skipping combining marks and ignorables."""
    if prev is None:
        return False
    if joiner == ZWJ and _is_emoji(prev) and nxt is not None and _is_emoji(nxt):
        return True
    if _script(prev) in _JOINER_SCRIPTS:
        return not (nxt is not None and is_alpha(nxt) and _script(nxt) not in _JOINER_SCRIPTS)
    return False


def is_tag(c: str) -> bool:
    return "\U000e0020" <= c <= CANCEL_TAG


def tag_ascii(c: str) -> str | None:
    if is_tag(c) and c != CANCEL_TAG:
        return chr(ord(c) - 0xE0000)
    return None


def _is_flag_tags(before: str | None, run: list[tuple[int, str]]) -> bool:
    """The tags of a subdivision flag such as England's: three to six letters or
    digits after a black flag, then the cancel tag."""
    if not run:
        return False
    spec, last = run[:-1], run[-1][1]
    if before != BLACK_FLAG or last != CANCEL_TAG or not 3 <= len(spec) <= 6:
        return False
    for _, c in spec:
        a = tag_ascii(c)
        if a is None or not (("a" <= a <= "z") or ("0" <= a <= "9")):
            return False
    return True


def _strip_invisible(text: str, tags: bool) -> tuple[list[Cell], list[Removed]]:
    out: list[Cell] = []
    removed: list[Removed] = []
    base: str | None = None  # last character that is neither a mark nor ignorable
    before: str | None = None  # the character just before, whatever it is
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        at = i
        i += 1
        if c == BRAILLE_BLANK:
            out.append(Cell(" ", at, at + 1))
            base = c
        elif is_tag(c):
            run = [(at, c)]
            while i < n and is_tag(text[i]):
                run.append((i, text[i]))
                i += 1
            last = run[-1][1]
            if _is_flag_tags(before, run):
                pass  # part of the flag: nothing to report
            elif tags and any(tag_ascii(t) is not None for _, t in run):
                # The hidden text is a text of its own: keep it apart from the
                # words around it.
                first_at = run[0][0]
                out.append(Cell(" ", first_at, first_at))
                for t_at, t in run:
                    a = tag_ascii(t)
                    if a is not None:
                        out.append(Cell(a, t_at, t_at + 1, TAG))
                last_at = run[-1][0]
                out.append(Cell(" ", last_at + 1, last_at + 1))
                base = " "
            else:
                removed.extend(Removed(t_at, t) for t_at, t in run)
            before = last
            continue
        elif _is_ignorable(c):
            legitimate = (c == ZWNJ or c == ZWJ) and legitimate_joiner(c, base, text[i] if i < n else None)
            # Variation selectors only pick an emoji or text form.
            cp = ord(c)
            selector = 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF
            if not legitimate and not selector:
                removed.append(Removed(at, c))
        else:
            out.append(Cell(c, at, at + 1))
            if not is_mark(c):
                base = c
        before = c
    return out, removed


# --- step 2: styled letters ---------------------------------------------------

# Region codes that have a flag, as one bit per second letter for each first
# letter: the ISO 3166-1 codes and the few extra ones emoji use.
_FLAGS = (
    0x2DF597C, 0x36F7BFB, 0x3F2FDED, 0x2005650, 0x01E00D5, 0x0025700, 0x15FB9FB, 0x01A3400,
    0x00F781C, 0x000D010, 0x342B1D0, 0x13E0507, 0x3FFFCFD, 0x212C975, 0x0001000, 0x14E3CF1,
    0x0000001, 0x0544010, 0x3AE7FDF, 0x26A7EED, 0x3043041, 0x0102155, 0x0040020, 0x0000400,
    0x0080010, 0x0401001,
)  # fmt: skip

REGIONAL = (0x1F1E6, 0x1F1FF)

# Enclosed letters that NFKC leaves alone or turns into "(a)".
_ENCLOSED = (
    (0x249C, 0x24B5, ord("a")),  # parenthesized small a-z: NFKC gives "(a)"
    (0x1F110, 0x1F129, ord("A")),  # parenthesized capital A-Z
    (0x1F150, 0x1F169, ord("A")),  # negative circled A-Z
    (0x1F170, 0x1F189, ord("A")),  # negative squared A-Z
)


def enclosed(c: str) -> str | None:
    cp = ord(c)
    for lo, hi, first in _ENCLOSED:
        if lo <= cp <= hi:
            return chr(first + cp - lo)
    return None


def is_regional(c: str) -> bool:
    return REGIONAL[0] <= ord(c) <= REGIONAL[1]


def _regional_index(c: str) -> int:
    return min(max(ord(c) - REGIONAL[0], 0), 25)


def _shows_as_flags(run: list[Cell]) -> bool:
    """Whether a run of regional indicators shows as flags only."""
    if len(run) % 2:
        return False
    for k in range(0, len(run), 2):
        if not _FLAGS[_regional_index(run[k].c)] & (1 << _regional_index(run[k + 1].c)):
            return False
    return True


_SQUARED_WORDS = {
    "\U0001f18e": "AB", "\U0001f191": "CL", "\U0001f192": "COOL", "\U0001f193": "FREE",
    "\U0001f194": "ID", "\U0001f195": "NEW", "\U0001f196": "NG", "\U0001f197": "OK",
    "\U0001f198": "SOS", "\U0001f199": "UP", "\U0001f19a": "VS",
}  # fmt: skip

# Digits in a circle that have no plain form in Unicode's own data.
_DINGBAT_DIGITS = (
    (0x24EB, 0x24F4, 11),  # negative circled 11-20
    (0x24F5, 0x24FE, 1),  # double circled 1-10
    (0x2776, 0x277F, 1),  # negative circled 1-10
    (0x2780, 0x2789, 1),  # sans-serif circled 1-10
    (0x278A, 0x2793, 1),  # negative sans-serif circled 1-10
    (0x1F10B, 0x1F10C, 0),  # sans-serif circled 0, negative: both zero
)


def _dingbat_number(c: str) -> int | None:
    cp = ord(c)
    if cp == 0x24FF:
        return 0
    if cp == 0x1F51F:
        return 10
    for lo, hi, first in _DINGBAT_DIGITS:
        if lo <= cp <= hi:
            return 0 if first == 0 else first + cp - lo
    return None


_SYMBOL_LETTERS = {"⭕": "o", "❌": "x", "✕": "x", "✖": "x", "\U0001f4b2": "s", "©": "c", "®": "r"}


def _plain_letters(text: list[Cell], emoji_letters: bool) -> list[Cell]:
    out: list[Cell] = []
    n = len(text)
    i = 0
    while i < n:
        cell = text[i]
        c = cell.c
        i += 1
        if c < "\x80":
            out.append(cell)
            continue
        if is_regional(c):
            start = i - 1
            while i < n and is_regional(text[i].c):
                i += 1
            run = text[start:i]
            flags = _shows_as_flags(run)
            # Without the option: three or more in a row spell a word, one or
            # two are a flag. With it: whatever does not show as flags is letters.
            spelled = (not flags) if emoji_letters else len(run) >= 3
            if spelled:
                mark = 0 if flags else ENCLOSED
                out.extend(Cell(chr(ord("A") + _regional_index(r.c)), r.start, r.end, r.flags | mark) for r in run)
            else:
                out.extend(run)
            continue
        plain = enclosed(c)
        if plain is not None:
            out.append(Cell(plain, cell.start, cell.end, cell.flags | ENCLOSED))
            continue
        if emoji_letters:
            word = _SQUARED_WORDS.get(c)
            if word is not None:
                # A word of its own, whatever it is glued to.
                out.append(cell.with_(" ").before())
                out.extend(Cell(letter, cell.start, cell.end, cell.flags | ENCLOSED) for letter in word)
                out.append(cell.with_(" ").after())
                continue
            number = _dingbat_number(c)
            if number is not None:
                if number >= 10:
                    out.append(cell.with_(chr(ord("0") + number // 10)))
                out.append(cell.with_(chr(ord("0") + number % 10)))
                continue
            letter = _SYMBOL_LETTERS.get(c)
            if letter is not None:
                if i >= 2 and is_alpha(text[i - 2].c) and i < n and is_alpha(text[i].c):
                    out.append(Cell(letter, cell.start, cell.end, cell.flags | ENCLOSED))
                    continue
        # Spanish and Portuguese ordinals (1ª, 2º) are not styled letters.
        if c == "ª" or c == "º":
            out.append(cell)
            continue
        p = _nfkc(c)
        flags = 0
        if len(p) == 1 and p != c and ((p.isascii() and p.isalpha()) or (p.isascii() and p.isdigit() and is_decimal(c))):
            cp = ord(c)
            if 0xFF00 <= cp <= 0xFFEF:
                flags = WIDE
            elif 0x2460 <= cp <= 0x24FF or 0x1F100 <= cp <= 0x1F1FF:
                flags = ENCLOSED
            else:
                flags = FONT
        out.append(cell.flagged(flags) if flags else cell)
    return _compose_all(_decompose(out, True))


# --- normalization that keeps track of positions -------------------------------


def _decompose(text: list[Cell], compatible: bool) -> list[Cell]:
    """Decompose every character and put combining marks in canonical order,
    as the first half of NFC and NFKC does."""
    out: list[Cell] = []
    done = 0  # everything before this is in its final order
    split = _nfkd if compatible else _nfd
    for cell in text:
        c = cell.c
        parts = c if c < "\x80" else split(c)
        for p in parts:
            if _ccc(p) == 0:
                if len(out) - done > 1:
                    out[done:] = sorted(out[done:], key=lambda m: _ccc(m.c))
                out.append(Cell(p, cell.start, cell.end, cell.flags))
                done = len(out)
            else:
                out.append(Cell(p, cell.start, cell.end, cell.flags))
    if len(out) - done > 1:
        out[done:] = sorted(out[done:], key=lambda m: _ccc(m.c))
    return out


def _compose_all(text: list[Cell]) -> list[Cell]:
    """Compose decomposed text, as the second half of NFC and NFKC does. A
    composed character stands for the code points of all its parts."""
    out: list[Cell] = []
    starter: Cell | None = None  # may still take marks
    marks: list[Cell] = []  # after the starter, not composed
    last_class: int | None = None  # of the last of `marks`
    for cell in text:
        klass = _ccc(cell.c)
        if starter is None:
            if klass == 0:
                starter = cell
            else:
                out.append(cell)
            continue
        # A mark of the same or a higher class in between blocks composition.
        blocked = last_class is not None and last_class >= klass
        if not blocked:
            composed = _compose(starter.c, cell.c)
            if composed is not None:
                starter.c = composed
                starter.absorb(cell)
                continue
        if klass == 0:
            out.append(starter)
            out.extend(marks)
            marks = []
            starter = cell
            last_class = None
        else:
            marks.append(cell)
            last_class = klass
    if starter is not None:
        out.append(starter)
    out.extend(marks)
    return out


def _lower(text: list[Cell], apply: bool) -> list[Cell]:
    """Lower-case, with the Greek final sigma written the same way everywhere.
    Upper-case letters are marked either way."""
    out: list[Cell] = []
    for cell in text:
        c = cell.c
        flags = cell.flags | UPPER if c.isupper() else cell.flags
        if apply:
            for low in c.lower():
                out.append(Cell("σ" if low == "ς" else low, cell.start, cell.end, flags))
        else:
            out.append(Cell(c, cell.start, cell.end, flags))
    return out


def _is_small_cap(c: str) -> bool:
    cp = ord(c)
    return 0x1D00 <= cp <= 0x1D2B or cp in (0x262, 0x26A, 0x274, 0x280, 0x28F, 0x299, 0x29C, 0x29F, 0xA730, 0xA731, 0xA7AF)


def _latin_lookalikes(text: list[Cell]) -> None:
    """Small capitals and IPA letters that pass for plain Latin ones: "ᴀ", "ɑ"."""
    table = _latin_letter()
    for cell in text:
        c = cell.c
        if ord(c) >= 0x250 and c in table and _script(c) == "Latin":
            cell.c = table[c]
            cell.flags |= SMALL_CAP if _is_small_cap(c) else ODD_LATIN


def _is_overlay(c: str) -> bool:
    return "̴" <= c <= "̸"


def _mark_stacks(text: list[Cell]) -> None:
    """Mark the letters that carry an overlay or a stack of three or more marks,
    without changing the text."""
    base: int | None = None
    stack = 0
    hits: list[tuple[int, int]] = []
    for i, cell in enumerate(text):
        for c in _nfd(cell.c):
            if is_nonspacing_or_enclosing(c):
                stack += 1
                if base is not None:
                    if _is_overlay(c):
                        hits.append((base, OVERLAY))
                    elif stack >= 3:
                        hits.append((base, STACK))
            else:
                base = i
                stack = 0
    for i, flag in hits:
        text[i].flags |= flag


def _strip_accents(text: list[Cell], overlays: bool) -> list[Cell]:
    """Drop marks on Latin letters; keep them in other scripts. A dropped mark's
    code points go to the character before it. With ``overlays``, a
    strike-through is dropped in every script."""
    out: list[Cell] = []
    base: tuple[str, int] | None = None  # the letter and where it is in `out`
    stack = 0
    for cell in _decompose(text, False):
        c = cell.c
        if is_nonspacing_or_enclosing(c):
            stack += 1
            if base is not None:
                if _is_overlay(c):
                    out[base[1]].flags |= OVERLAY
                elif stack >= 3:
                    out[base[1]].flags |= STACK
            if (
                is_enclosing(c)
                or (overlays and _is_overlay(c))
                or script_of(None if base is None else base[0]) in ("Latin", "Common", "Unknown")
            ):
                if out:
                    out[-1].cover(cell)
                continue
        else:
            base = (c, len(out))
            stack = 0
        out.append(cell)
    return _compose_all(_decompose(out, False))


# --- step 3: spaced-out letters -----------------------------------------------

_SEPARATORS = frozenset(" .-_*·•|/\\~+")


def is_separator(c: str) -> bool:
    return c in _SEPARATORS


def spaced_run(text: list[str], i: int) -> tuple[int, int] | None:
    """The spaced-out run that starts at ``i``, if one does: where it ends and
    the distance from one of its letters to the next."""
    n = len(text)

    def alnum_at(k: int) -> bool:
        return k < n and is_alnum(text[k])

    if not alnum_at(i) or (i > 0 and alnum_at(i - 1)):
        return None
    sep_len = 0
    while sep_len < 4 and i + 1 + sep_len < n and text[i + 1 + sep_len] in _SEPARATORS:
        sep_len += 1
    if not 1 <= sep_len <= 3 or not alnum_at(i + 1 + sep_len):
        return None
    sep = text[i + 1 : i + 1 + sep_len]
    step = sep_len + 1
    end = i + 1 + step  # after the second letter
    repeats = 0  # more (separator, letter) pairs after it
    while text[end : end + sep_len] == sep and alnum_at(end + sep_len):
        end += step
        repeats += 1
    # The run must end at a word boundary. If it does not, the last letter
    # starts a longer word: give it back.
    if alnum_at(end):
        if repeats == 0:
            return None
        repeats -= 1
        end -= step
    return (end, step) if repeats >= 1 else None


def _join_same(text: list[Cell]) -> list[Cell]:
    """The original rule: the same separator between every two letters."""
    chars = [cell.c for cell in text]
    out: list[Cell] = []
    i = 0
    n = len(text)
    while i < n:
        run = spaced_run(chars, i)
        if run is None:
            out.append(text[i])
            i += 1
            continue
        end, step = run
        letters = text[i:end:step]
        if sum(1 for cell in letters if is_alpha(cell.c)) >= 2:
            out.extend(cell.flagged(SPACED) for cell in letters)
        else:
            out.extend(text[i:end])
        i = end
    return out


def is_split_separator(c: str) -> bool:
    """What may stand between two letters of a split word."""
    return c in _SEPARATORS or c.isspace() or "‐" <= c <= "―" or c in "‧∙⋅"


def is_line_break(c: str) -> bool:
    return c in "\n\r\x0b\x0c\x85  "


def _gap_of(separators: list[str]) -> tuple[bool, bool, int]:
    """(has whitespace, has punctuation, width of its whitespace); a line break
    counts for a hundred spaces."""
    space = punctuation = False
    width = 0
    for c in separators:
        if c.isspace():
            space = True
            width += 100 if is_line_break(c) else 1
        else:
            punctuation = True
    return space, punctuation, width


def _is_operator(c: str) -> bool:
    return c in "*+/|\\~"


def _is_apostrophe(c: str) -> bool:
    return c in "'’ʼ"


_VOWEL_LIKE = frozenset("aeiouy0134аеёиоуыэюяіїєўαεηιουωάέήίόύώ")


def _is_vowel_like(c: str) -> bool:
    return lower_one(c) in _VOWEL_LIKE


class SplitWord:
    """What the wider rule knows about a run of single letters."""

    __slots__ = ("len", "letters", "alphabet", "repeated", "no_vowel", "upper")

    def __init__(self, singles: list[Cell]) -> None:
        n = len(singles)
        self.len = n
        letter_cells = [s for s in singles if is_alpha(s.c)]
        self.letters = len(letter_cells)
        pairs = list(zip(singles, singles[1:]))
        # "a b c d": consecutive letters of the alphabet.
        self.alphabet = n >= 2 and all(is_alpha(a.c) and ord(b.c) == ord(a.c) + 1 for a, b in pairs)
        # The same character every time: a stutter.
        self.repeated = n >= 2 and all(a.c == b.c for a, b in pairs)
        first_script = _script(letter_cells[0].c) if letter_cells else "Unknown"
        # Latin, Greek or Cyrillic letters with no vowel among them: initials.
        self.no_vowel = first_script in ("Latin", "Greek", "Cyrillic") and not any(
            _is_vowel_like(s.c) for s in singles
        )
        # Every letter was upper-case.
        self.upper = self.letters > 0 and all(s.flags & UPPER for s in letter_cells)

    def is_word(self) -> bool:
        return (
            self.len >= 4
            and self.letters >= 2
            and self.letters * 2 >= self.len
            and not self.alphabet
            and not self.repeated
            and not self.no_vowel
        )


def is_abbreviation(word: SplitWord, dotted: Iterable[bool], dot_after: bool) -> bool:
    """"U.S.A.", "a.s.a.p.", "J. R. R. Tolkien": letters with a dot after each."""
    return word.len <= 4 and (dot_after or word.upper) and all(dotted)


def _join_split(text: list[Cell]) -> list[Cell]:
    """The wider rule: any mix of separators, but not lists, initials or
    abbreviations. See ``Options.split_letters``."""
    chars = [cell.c for cell in text]
    n = len(chars)
    alnum = [is_alnum(c) for c in chars]

    def single_at(k: int) -> bool:
        if k >= n or not alnum[k]:
            return False
        if k > 0 and (alnum[k - 1] or _is_apostrophe(chars[k - 1])):
            return False
        if k + 1 < n and (alnum[k + 1] or _is_apostrophe(chars[k + 1])):
            return False
        return True

    out: list[Cell] = []
    i = 0
    while i < n:
        if not single_at(i):
            out.append(text[i])
            i += 1
            continue
        # Follow the chain of singles for as long as the gaps are of one kind.
        singles = [i]
        kind: tuple[bool, bool, int] | None = None
        end = i + 1  # after the last single
        changed_kind = False
        first_gap: list[str] = []
        expression = False
        while True:
            gap_len = 0
            while gap_len < 4 and end + gap_len < n and is_split_separator(chars[end + gap_len]):
                gap_len += 1
            nxt = end + gap_len
            if not 1 <= gap_len <= 3 or not single_at(nxt):
                break
            here = chars[end:nxt]
            gap = _gap_of(here)
            if kind is None:
                kind = gap
                first_gap = here
            else:
                # Operators that change from gap to gap are arithmetic.
                if here != first_gap and any(_is_operator(c) for c in here + first_gap):
                    expression = True
                # A wider stretch of whitespace is the gap between two words,
                # and so is whitespace among dots or dashes.
                if (gap[0], gap[1]) != (kind[0], kind[1]) or gap[2] > kind[2]:
                    changed_kind = True
                    break
            singles.append(nxt)
            end = nxt + 1
        word = SplitWord([text[k] for k in singles])

        def dotted_gaps() -> Iterable[bool]:
            for a, b in zip(singles, singles[1:]):
                gap = chars[a + 1 : b]
                yield gap[0] == "." and all(c == " " for c in gap[1:]) and len(gap) <= 2

        dot_after = end < n and chars[end] == "."
        if word.is_word() and not expression and not is_abbreviation(word, dotted_gaps(), dot_after):
            out.extend(text[k].flagged(SPACED) for k in singles)
            i = end
        elif changed_kind and len(singles) <= 3:
            # Too short, and the next gap is of another kind: the last single
            # may start a word of its own.
            last = singles[-1]
            out.extend(text[i:last])
            i = last
        else:
            out.extend(text[i:end])
            i = end
    return out


# --- step 4: mixed alphabets inside one word ----------------------------------


def fold_word(word: list[str]) -> list[str]:
    """Fold the odd letters of a word that mixes look-alike alphabets into its
    main one."""
    counts = [0] * len(_LOOKALIKE)
    index = {s: k for k, s in enumerate(_LOOKALIKE)}

    def alphabet(c: str) -> int | None:
        k = index.get(_script(c))
        return k if k is not None and is_alpha(c) else None

    for c in word:
        k = alphabet(c)
        if k is not None:
            counts[k] += 1
    if sum(1 for x in counts if x > 0) < 2:
        return word
    # The most used alphabet; the earlier one in the list wins a tie.
    target = 0
    for k in range(1, len(counts)):
        if counts[k] > counts[target]:
            target = k
    out = []
    for c in word:
        k = alphabet(c)
        folded = None
        if k is not None and k != target:
            folded = latin_letter(c) if _LOOKALIKE[target] == "Latin" else letter_in_script(c, _LOOKALIKE[target])
        out.append(folded or c)
    return out


def _fold_mixed(text: list[Cell]) -> None:
    chars = [cell.c for cell in text]
    n = len(chars)
    i = 0
    while i < n:
        if not is_alnum(chars[i]):
            i += 1
            continue
        start = i
        while i < n and is_alnum(chars[i]):
            i += 1
        folded = fold_word(chars[start:i])
        for k, c in enumerate(folded):
            cell = text[start + k]
            if cell.c != c:
                cell.c = c
                cell.flags |= MIXED


# --- step 5: leetspeak ---------------------------------------------------------

_LEET = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "9": "g",
         "@": "a", "$": "s", "!": "i", "|": "l", "€": "e"}  # fmt: skip


def leet_letter(c: str) -> str | None:
    return _LEET.get(c)


def is_leet_symbol(c: str) -> bool:
    return c in "@$!|"


def is_leet_token_char(c: str) -> bool:
    return is_alnum(c) or c in "@$!|€"


def unleet(text: list[str]) -> list[str]:
    """Read digits and symbols inside words as letters: "fr33" -> "free"."""
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        if not is_leet_token_char(text[i]):
            out.append(text[i])
            i += 1
            continue
        start = i
        while i < n and is_leet_token_char(text[i]):
            i += 1
        token = text[start:i]
        if not any(is_alpha(c) for c in token):
            out.extend(token)
            continue
        last = len(token) - 1
        for k, c in enumerate(token):
            if is_leet_symbol(c) and (k == 0 or k == last):
                out.append(c)
            else:
                out.append(_LEET.get(c, c))
    return out


# Everyday names that have a digit between letters and are not leetspeak.
_NOT_LEET = frozenset(
    ["a11y", "a1c", "c3po", "d3js", "g11n", "h1b", "h1n1", "h1z1", "hba1c", "i18n", "k3s", "l10n",
     "log4j", "m1a1", "m4a", "m4v", "mp3s", "mp4s", "s3cmd", "s3fs", "sha1sum", "slf4j", "t1d",
     "v1alpha1", "v1beta1", "w3c", "w3schools", "x11vnc"]
)  # fmt: skip


def _is_telling_stand_in(c: str) -> bool:
    """Stand-ins for vowels, and the dollar sign: what leetspeak is made of."""
    return c in "0134@!€$"


def _is_link_like(chunk: str) -> bool:
    """A link, an address or a path: its words are not read as leetspeak."""
    at = chunk.find("@")
    return (
        "://" in chunk
        or chunk.startswith("www.")
        or ("/" in chunk and "." in chunk)
        or (at >= 0 and "." in chunk[at:])
    )


_CODE_CHARS = frozenset("/\\=_#<>{}[]`")


def _is_code_like(chunk: str) -> bool:
    """Code, a file name, a handle: leetspeak in it is not counted as strong."""
    n = len(chunk)
    for k, c in enumerate(chunk):
        if c in _CODE_CHARS or (c == "." and k + 1 < n and is_alnum(chunk[k + 1])):
            return True
    return False


def _is_episode(lowered: str) -> bool:
    """"s01e05": a season and an episode."""
    if not lowered.startswith("s"):
        return False
    season, sep, episode = lowered[1:].partition("e")
    if not sep:
        return False

    def number(s: str) -> bool:
        return bool(s) and all("0" <= ch <= "9" for ch in s)

    return number(season) and number(episode)


def _reads_like_a_word(token: list[str]) -> bool:
    """Once its stand-ins are read as letters: it has a vowel and no five
    consonants in a row."""
    vowel = False
    consonants = 0
    for c in token:
        letter = lower_one(_LEET.get(c, c))
        if letter in "aeiouy":
            vowel = True
            consonants = 0
        elif "a" <= letter <= "z":
            consonants += 1
            if consonants >= 5:
                return False
        else:
            consonants = 0
    return vowel


_HEX = frozenset("0123456789abcdefABCDEF")


def _read_token(token: list[str], cells: list[Cell], link_like: bool, code_like: bool) -> tuple[bool, bool]:
    """How a token of letters, digits and symbols reads: (leet, strong)."""
    none = (False, False)
    letters = sum(1 for c in token if is_alpha(c))
    if link_like or letters < 2 or not any(c in _LEET for c in token):
        return none
    # The stand-ins are for Latin letters: "午後3時" is three o'clock.
    if any(is_alpha(c) and not c.isascii() for c in token):
        return none
    # A number that is not all stand-ins, or a long one, is a number.
    digits = 0
    for c in token:
        if "0" <= c <= "9":
            digits += 1
            if digits >= 3 or c not in _LEET:
                return none
        else:
            if is_alnum(c) and not is_alpha(c):
                return none  # a digit of another script, a fraction
            digits = 0
    # Hexadecimal: a colour, a hash.
    if (len(token) >= 6 and all(c in _HEX for c in token)) or token[:2] == ["0", "x"]:
        return none
    # Lower-case, upper-case or capitalized; mixed case is a name or an id.
    uppers = sum(1 for cell in cells if is_alpha(cell.c) and cell.flags & UPPER)
    capitalized = uppers == 1 and bool(cells) and bool(cells[0].flags & UPPER)
    if uppers != 0 and uppers != letters and not capitalized:
        return none
    lowered = "".join(lower_one(c) for c in token)
    name = lowered.strip("@$!|")
    if name in _NOT_LEET or _is_episode(name):
        return none
    # Stand-ins between two letters, and a doubled "3", "0" or "€" at the end
    # ("fr33"), are what tells leetspeak from "mp3" and "covid19".
    inside = 0
    telling = False
    n = len(token)
    k = 0
    while k < n:
        if token[k] not in _LEET:
            k += 1
            continue
        start = k
        while k < n and token[k] in _LEET:
            k += 1
        run = token[start:k]
        after_letter = start > 0 and is_alpha(token[start - 1])
        if after_letter and k < n and is_alpha(token[k]):
            inside += 1
            telling = telling or any(_is_telling_stand_in(c) for c in run)
        elif (
            after_letter
            and k == n
            and start >= 2
            and len(run) >= 2
            and run[0] in "30€"
            and all(c == run[0] for c in run)
            and all(is_alpha(c) for c in token[:start])
        ):
            telling = True
    if not telling:
        return none
    # Two stand-ins are what a user name has ("p4tr1ck"); three are a habit.
    strong = inside >= 3 and token[0] != "@" and not code_like and _reads_like_a_word(token)
    return True, strong


def _unleet_cells(text: list[Cell], everywhere: bool) -> None:
    """Read digits and symbols as letters. ``everywhere`` is the original rule
    (``Options.leet``); otherwise only where the context shows leetspeak."""
    chars = [cell.c for cell in text]
    read_everywhere = unleet(chars) if everywhere else []
    n = len(chars)
    chunk_start = 0
    while chunk_start < n:
        # A chunk: up to the next whitespace.
        chunk_end = chunk_start
        while chunk_end < n and not chars[chunk_end].isspace():
            chunk_end += 1
        chunk = "".join(chars[chunk_start:chunk_end])
        link_like = _is_link_like(chunk)
        code_like = _is_code_like(chunk)
        i = chunk_start
        while i < chunk_end:
            if not is_leet_token_char(chars[i]):
                i += 1
                continue
            start = i
            while i < chunk_end and is_leet_token_char(chars[i]):
                i += 1
            leet, strong_reading = _read_token(chars[start:i], text[start:i], link_like, code_like)
            strong = LEET_STRONG if strong_reading else 0
            last = i - 1
            for k in range(start, last + 1):
                c = chars[k]
                if everywhere:
                    read = read_everywhere[k]
                elif not leet or (is_leet_symbol(c) and (k == start or k == last)):
                    read = c
                else:
                    read = _LEET.get(c, c)
                if read != c:
                    text[k].c = read
                    text[k].flags |= LEET | strong
        chunk_start = chunk_end + 1


# --- the pipeline ---------------------------------------------------------------


def _collapse_spaces(text: list[Cell]) -> list[Cell]:
    """Runs of whitespace become one space; none at either end."""
    out: list[Cell] = []
    pending: Cell | None = None
    for cell in text:
        if cell.c.isspace():
            if pending is not None:
                pending.absorb(cell)
            else:
                pending = cell.with_(" ")
        else:
            if pending is not None:
                if out:
                    out.append(pending)
                pending = None
            out.append(cell)
    return out


def trace(text: str, options: Options) -> tuple[list[Cell], list[Removed]]:
    """Unmask ``text``, keeping track of where every character came from."""
    visible, removed = _strip_invisible(text, options.tags)
    plain = _plain_letters(visible, options.emoji_letters)
    cells = _lower(plain, options.lower)
    _latin_lookalikes(cells)
    if options.accents:
        cells = _strip_accents(cells, options.strike_through)
    else:
        _mark_stacks(cells)
    cells = _join_split(cells) if options.split_letters else _join_same(cells)
    if options.lower:
        _fold_mixed(cells)
    if options.leet or options.leet_in_context:
        _unleet_cells(cells, options.leet)
    return _collapse_spaces(cells), removed
