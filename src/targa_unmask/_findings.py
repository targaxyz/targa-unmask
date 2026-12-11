"""Findings: each disguised word, where it is, how sure we are and why.

A port of ``findings.rs`` in the Rust crate targa-unmask.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from typing import TYPE_CHECKING

from targa_finding import Confidence, Finding, Kind, Reason, Span

from ._mapped import (
    ENCLOSED,
    FONT,
    LEET,
    LEET_STRONG,
    MIXED,
    ODD_LATIN,
    OVERLAY,
    SMALL_CAP,
    SPACED,
    STACK,
    STYLED,
    TAG,
    TRICKS,
    UPPER,
    WIDE,
    Cell,
    Removed,
    SplitWord,
    is_abbreviation,
    is_alnum,
    is_alpha,
    is_line_break,
    is_mark,
    is_split_separator,
    lower_one,
    trace,
)
from ._tables import _is_ignorable, _script

if TYPE_CHECKING:
    from . import Options

LOW, MEDIUM, HIGH = Confidence.LOW, Confidence.MEDIUM, Confidence.HIGH


class Offsets:
    """Turns code-point ranges of one text into :class:`Span` objects in
    constant time, whatever the number of spans."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.ascii = text.isascii()
        if not self.ascii:
            b = [0]
            u = [0]
            nb = nu = 0
            for c in text:
                cp = ord(c)
                nb += 1 if cp < 0x80 else 2 if cp < 0x800 else 3 if cp < 0x10000 else 4
                nu += 2 if cp >= 0x10000 else 1
                b.append(nb)
                u.append(nu)
            self.bytes = b
            self.utf16 = u

    def span(self, start: int, end: int) -> Span:
        n = len(self.text)
        start = min(max(start, 0), n)
        end = min(max(end, start), n)
        if self.ascii:
            return Span(start, end, start, end, start, end)
        return Span(start, end, self.bytes[start], self.bytes[end], self.utf16[start], self.utf16[end])


class _Why:
    __slots__ = ("label", "confidence", "code", "detail")

    def __init__(self, label: str, confidence: Confidence, code: str, detail: str) -> None:
        self.label = label
        self.confidence = confidence
        self.code = code
        self.detail = detail


_RANK = {"tags": 0, "invisible": 1, "styled": 2, "spaced": 3, "mixed_script": 4, "leet": 5}

# --- naming characters ----------------------------------------------------------

_NAMES = {
    0x20: "space", 0x09: "tab", 0xA0: "no-break space", 0xAD: "soft hyphen",
    0x34F: "combining grapheme joiner", 0x61C: "Arabic letter mark",
    0x115F: "Hangul filler", 0x1160: "Hangul filler", 0x3164: "Hangul filler", 0xFFA0: "Hangul filler",
    0x180E: "Mongolian vowel separator", 0x200B: "zero-width space", 0x200C: "zero-width non-joiner",
    0x200D: "zero-width joiner", 0x200E: "left-to-right mark", 0x200F: "right-to-left mark",
    0x202A: "left-to-right embedding", 0x202B: "right-to-left embedding",
    0x202C: "pop directional formatting", 0x202D: "left-to-right override",
    0x202E: "right-to-left override", 0x2060: "word joiner", 0x2066: "left-to-right isolate",
    0x2067: "right-to-left isolate", 0x2068: "first strong isolate", 0x2069: "pop directional isolate",
    0xFEFF: "zero-width no-break space",
}  # fmt: skip


def _name_of(c: str) -> str | None:
    """A name for a character that shows as nothing or as blank space."""
    cp = ord(c)
    name = _NAMES.get(cp)
    if name is not None:
        return name
    if 0x2061 <= cp <= 0x2064:
        return "invisible operator"
    if 0xE0000 <= cp <= 0xE007F:
        return "tag character"
    if is_line_break(c):
        return "line break"
    if c.isspace():
        return "space"
    if _is_ignorable(c):
        return "invisible character"
    return None


def _show(c: str) -> str:
    """"а (U+0430)", "zero-width space (U+200B)"."""
    name = _name_of(c)
    return f"{name if name is not None else c} (U+{ord(c):04X})"


def _show_all(chars) -> str:
    """The first three different characters by name, then how many more."""
    seen: list[str] = []
    more = 0
    for c in chars:
        if c in seen:
            continue
        if len(seen) < 3:
            seen.append(c)
        else:
            more += 1
    out = ", ".join(_show(c) for c in seen)
    if more > 0:
        out += f" and {more} more"
    return out


def _script_name(script: str) -> str:
    return script if script in ("Latin", "Greek", "Cyrillic", "Armenian", "Cherokee", "Lisu") else "another alphabet"


def _original(text: str, cell: Cell) -> str:
    """The character of the original text a cell stands for (the first, when it
    stands for several)."""
    if cell.start < cell.end <= len(text):
        return text[cell.start]
    return cell.c


def _range_of(cells: list[Cell]) -> tuple[int, int]:
    if not cells:
        return 0, 0
    start = min(c.start for c in cells)
    end = max(c.end for c in cells)
    return start, max(start, end)


# --- invisible characters -------------------------------------------------------

_WORDS = frozenset({"Latin", "Greek", "Cyrillic", "Armenian", "Hebrew", "Georgian", "Cherokee", "Lisu"})
_UNBROKEN = frozenset({"Thai", "Lao", "Tibetan", "Myanmar", "Khmer", "Hiragana", "Katakana", "Bopomofo", "Han"})


def _spacing(c: str) -> str:
    """How a script writes words: "words", "unbroken" or "other"."""
    if c.isascii() and c.isalnum():
        return "words"
    s = _script(c)
    if s in _WORDS:
        return "words"
    if s in _UNBROKEN:
        return "unbroken"
    return "other"


_SOFT_HYPHEN = "­"


def _is_override(c: str) -> bool:
    return c in "‭‮"


def _is_bidi_formatting(c: str) -> bool:
    return c in "؜‎‏" or "‪" <= c <= "‬" or "⁦" <= c <= "⁩"


def _invisible_inside(word: list[Cell], inside: list[Removed], out: list[_Why]) -> None:
    letters = sum(1 for cell in word if is_alpha(cell.c))
    hyphens = sum(1 for r in inside if r.c == _SOFT_HYPHEN)
    if hyphens > 0:
        # A soft hyphen marks where a long word may break. One every few
        # letters is typesetting; one after nearly every letter is not.
        out.append(
            _Why(
                "invisible",
                HIGH if hyphens * 3 >= letters else LOW,
                "soft_hyphen",
                f"{hyphens} soft hyphen (U+00AD) inside a word of {letters} letters",
            )
        )
    confidence: Confidence | None = None
    named: list[str] = []
    starts = [cell.start for cell in word]
    for removed in inside:
        if removed.c == _SOFT_HYPHEN:
            continue
        # The letters on either side of it, past any marks (not far past).
        after = bisect_left(starts, removed.at)
        left = next((cell for cell in reversed(word[max(0, after - 8) : after]) if not is_mark(cell.c)), None)
        right = next((cell for cell in word[after : after + 8] if not is_mark(cell.c)), None)
        if left is not None and right is not None:
            lc, rc = left.c, right.c
        elif left is not None or right is not None:
            one = left if left is not None else right
            assert one is not None
            lc = rc = one.c
        else:
            lc = rc = "́"
        # Bidi formatting belongs where the direction changes: between a
        # letter and a number, or between two alphabets.
        if _is_bidi_formatting(removed.c) and not (is_alpha(lc) and is_alpha(rc) and _script(lc) == _script(rc)):
            continue
        named.append(removed.c)
        sl, sr = _spacing(lc), _spacing(rc)
        if sl == "words" and sr == "words":
            here = HIGH
        elif sl == "unbroken" or sr == "unbroken":
            here = LOW
        else:
            here = MEDIUM
        confidence = here if confidence is None else max(confidence, here)
    if confidence is not None:
        out.append(_Why("invisible", confidence, "invisible_inside_word", f"{_show_all(named)} inside a word"))


def _invisible_alone(removed: list[Removed], used: list[bool], offsets: Offsets, out: list[Finding]) -> None:
    """Invisible characters that are not inside a word: one finding for each run."""
    i = 0
    n = len(removed)
    while i < n:
        if used[i]:
            i += 1
            continue
        start = i
        end = removed[i].at + 1
        i += 1
        while i < n and not used[i] and removed[i].at == end:
            end += 1
            i += 1
        run = removed[start:i]

        # Ordinary where they stand alone: bidi formatting, and a byte order
        # mark at the very start.
        def told(r: Removed) -> bool:
            return not (_is_bidi_formatting(r.c) or (r.c == "﻿" and r.at == 0))

        shown = [r.c for r in run if told(r)]
        count = len(shown)
        if count == 0:
            continue
        chars = _show_all(shown)
        if any(_is_override(r.c) for r in run):
            why = _Why("invisible", MEDIUM, "bidi_override", f"{chars} reverses the order the text is shown in")
        elif count >= 4:
            why = _Why("invisible", MEDIUM, "invisible_run", f"{count} invisible characters in a row: {chars}")
        else:
            why = _Why("invisible", LOW, "invisible_character", f"{chars} between words")
        out.append(_finish("", offsets.span(run[0].at, end), [why]))


# --- styled letters -------------------------------------------------------------

_STYLED_KINDS = (
    (WIDE, "fullwidth_letters", "fullwidth", 3),
    (FONT, "styled_letters", "styled", 3),
    (ENCLOSED, "enclosed_letters", "enclosed", 3),
    (SMALL_CAP, "small_capitals", "small capital", 3),
    (ODD_LATIN, "lookalike_latin_letters", "phonetic", 1 << 62),
    (OVERLAY, "strike_through", "struck-through", 3),
    (STACK, "stacked_marks", "mark-stacked", 2),
)


def _styled(text: str, word: list[Cell], cjk: bool, out: list[_Why]) -> None:
    # Letters in a styled form, counted once for each character of the
    # original. Fullwidth letters are ordinary in Chinese, Japanese and Korean.
    def counted(flags: int) -> int:
        count = 0
        last = None
        for cell in word:
            if cell.flags & flags and is_alpha(cell.c) and last != cell.start:
                count += 1
                last = cell.start
        return count

    fancy = counted(FONT | ENCLOSED | SMALL_CAP) + (0 if cjk else counted(WIDE))
    for flag, code, name, enough in _STYLED_KINDS:
        if not any(cell.flags & flag for cell in word):
            continue
        if flag in (OVERLAY, STACK):
            sure = counted(flag) >= enough
        elif (flag == WIDE and cjk) or flag == ODD_LATIN:
            sure = False
        else:
            sure = fancy >= enough
        if flag == OVERLAY:
            detail = "letters with a strike-through or other overlay mark"
        elif flag == STACK:
            detail = "letters under a stack of three or more marks"
        else:
            detail = f"{name} {_show_all(_original(text, cell) for cell in word if cell.flags & flag)} for plain letters"
        out.append(_Why("styled", MEDIUM if sure else LOW, code, detail))


# --- spaced-out letters ---------------------------------------------------------

_ONE_LETTER_WORDS = frozenset("aeiouyабвжзийкосуяіηοή")


def _spaced(text: str, word: list[Cell], out: list[_Why]) -> None:
    singles = [cell for cell in word if cell.flags & SPACED]
    split = SplitWord(singles)
    if split.len < 2:
        return
    # What stood between the letters in the original.
    separators: list[str] = []
    all_space = True
    all_hyphen = True
    dotted: list[bool] = []
    for a, b in zip(singles, singles[1:]):
        between = text[a.end : b.start] if a.end <= b.start else ""
        gap = [c for c in between if is_split_separator(c)]
        all_space = all_space and all(c.isspace() for c in gap)
        all_hyphen = all_hyphen and gap == ["-"]
        dotted.append(bool(gap) and gap[0] == "." and len(gap) <= 2 and all(c == " " for c in gap[1:]))
        for c in gap:
            c = "\n" if is_line_break(c) else c
            if len(separators) < 8 and c not in separators:
                separators.append(c)
    punctuation = [c for c in separators if not c.isspace()]
    all_dotted = all(dotted)
    dot_after = text[singles[-1].end : singles[-1].end + 1] == "."
    first_script = next((_script(cell.c) for cell in singles if is_alpha(cell.c)), "Common")
    notes = all("a" <= lower_one(cell.c) <= "g" for cell in singles)

    ordinary = (
        split.len <= 3
        or not split.is_word()
        or is_abbreviation(split, dotted, dot_after)
        or (all_space and all(lower_one(cell.c) in _ONE_LETTER_WORDS for cell in singles))
        or (all_space and first_script == "Hangul")
        or (split.upper and not all_space and split.len <= 5)
        or (split.upper and (all_hyphen or all_dotted))
        or (split.upper and all_space and (split.len <= 4 or notes))
    )
    deliberate = (
        any(c in "_*·•‧∙⋅" for c in punctuation)
        or len(punctuation) >= 2
        or ((all_dotted or all_hyphen) and not split.upper and split.len >= 5)
    )
    confidence = LOW if ordinary else HIGH if deliberate else MEDIUM
    out.append(
        _Why(
            "spaced",
            confidence,
            "spaced_letters",
            f"{split.len} single characters separated by {_show_all(separators)}",
        )
    )


# --- mixed alphabets ------------------------------------------------------------

# Russian and Ukrainian case endings, as people add them to a foreign name.
_ENDINGS = frozenset(
    ["а", "у", "е", "ы", "и", "я", "ю", "і", "ом", "ов", "ам", "ах", "ой", "ем", "ка", "ки", "ку", "ке", "ів", "ами"]
)


def _is_name_with_ending(text: str, word: list[Cell]) -> bool:
    """A capitalized Latin name of three or more letters with a Cyrillic ending."""
    originals = [_original(text, cell) for cell in word]
    split = next((k for k, c in enumerate(originals) if _script(c) == "Cyrillic"), None)
    if split is None:
        return False
    name, ending = originals[:split], originals[split:]
    return (
        len(name) >= 3
        and all(is_alpha(c) and _script(c) == "Latin" for c in name)
        and bool(word[0].flags & UPPER)
        and all(not cell.flags & UPPER for cell in word[split:])
        and "".join(lower_one(c) for c in ending) in _ENDINGS
    )


def _mixed(text: str, word: list[Cell], out: list[_Why]) -> None:
    folded = [(k, cell) for k, cell in enumerate(word) if cell.flags & MIXED]
    if not folded:
        return
    first, first_cell = folded[0]
    count = len(folded)
    into = _script(first_cell.c)
    source = _script(lower_one(_original(text, first_cell)))
    # One Greek letter at the edge of a Latin word is a symbol: "cosα", "ρgh".
    symbol = (
        count == 1
        and source == "Greek"
        and into == "Latin"
        and (
            all(not is_alpha(cell.c) for cell in word[:first])
            or all(not is_alpha(cell.c) for cell in word[first + 1 :])
        )
    )
    ordinary = symbol or (into == "Latin" and _is_name_with_ending(text, word))
    chars = _show_all(_original(text, cell) for _, cell in folded)
    out.append(
        _Why(
            "mixed_script",
            LOW if ordinary else HIGH,
            "mixed_scripts",
            f"{_script_name(source)} {chars} inside a {_script_name(into)} word",
        )
    )


# --- leetspeak ------------------------------------------------------------------


def _leet(text: str, word: list[Cell], out: list[_Why]) -> None:
    read = [cell for cell in word if cell.flags & LEET]
    if not read:
        return
    strong = any(cell.flags & LEET_STRONG for cell in read)
    pairs: list[str] = []
    more = 0
    for cell in read:
        pair = f"{_show(_original(text, cell))} read as {cell.c}"
        if pair in pairs:
            continue
        if len(pairs) < 3:
            pairs.append(pair)
        else:
            more += 1
    detail = ", ".join(pairs)
    if more > 0:
        detail += f" and {more} more"
    out.append(_Why("leet", MEDIUM if strong else LOW, "leetspeak", detail))


# --- putting it together --------------------------------------------------------


def _finish(value: str, span: Span, reasons: list[_Why]) -> Finding:
    """One finding from its reasons: the label is the surest reason's, and two
    different tricks that are each likely make the finding sure."""
    reasons = sorted(reasons, key=lambda w: (-w.confidence.rank, _RANK.get(w.label, 99)))
    label = reasons[0].label if reasons else "invisible"
    confidence = reasons[0].confidence if reasons else LOW
    if any(w.confidence >= MEDIUM and w.label != label for w in reasons):
        confidence = HIGH
    return Finding(
        Kind.DISGUISE,
        label,
        value,
        span=span,
        confidence=confidence,
        reasons=tuple(Reason(w.code, w.detail) for w in reasons),
    )


def _tags(run: list[Cell], offsets: Offsets) -> Finding:
    """The text hidden in a run of tag characters."""
    value = "".join(cell.c for cell in run)
    count = 0
    last = None
    for cell in run:
        if last != cell.start:
            count += 1
            last = cell.start
    why = _Why(
        "tags",
        HIGH,
        "tag_characters",
        f"{count} invisible tag characters (U+E0020 to U+E007E) spell out hidden text",
    )
    return _finish(value.strip(), offsets.span(*_range_of(run)), [why])


_CJK = frozenset({"Han", "Hiragana", "Katakana", "Bopomofo", "Hangul"})


def findings(text: str, options: Options) -> list[Finding]:
    cells, removed = trace(text, options)
    offsets = Offsets(text)
    removed_at = [r.at for r in removed]
    used = [False] * len(removed)
    cjk: bool | None = None
    out: list[Finding] = []
    n = len(cells)
    i = 0
    while i < n:
        start = i
        if cells[i].flags & TAG:
            while i < n and cells[i].flags & TAG:
                i += 1
            out.append(_tags(cells[start:i], offsets))
            continue
        if not is_alnum(cells[i].c):
            i += 1
            continue
        # A word: letters and numbers, with the marks written on them.
        while i < n and (is_alnum(cells[i].c) or is_mark(cells[i].c)) and not cells[i].flags & TAG:
            i += 1
        word = cells[start:i]
        s0, s1 = _range_of(word)
        # Invisible characters strictly inside the word.
        lo = bisect_right(removed_at, s0)
        hi = max(bisect_left(removed_at, s1), lo)
        flags = 0
        for cell in word:
            flags |= cell.flags
        if not flags & TRICKS and lo == hi:
            continue
        reasons: list[_Why] = []
        if lo < hi:
            for k in range(lo, hi):
                used[k] = True
            _invisible_inside(word, removed[lo:hi], reasons)
        if flags & STYLED:
            if cjk is None:
                cjk = any(_script(c) in _CJK for c in text if not c.isascii())
            _styled(text, word, cjk, reasons)
        if flags & SPACED:
            _spaced(text, word, reasons)
        if flags & MIXED:
            _mixed(text, word, reasons)
        if flags & LEET:
            _leet(text, word, reasons)
        if not reasons:
            continue
        out.append(_finish("".join(cell.c for cell in word), offsets.span(s0, s1), reasons))
    # Tag characters that were not decoded count as invisible ones.
    _invisible_alone(removed, used, offsets, out)
    out.sort(key=lambda f: (f.span.start, f.span.end) if f.span is not None else (-1, -1))
    return out
