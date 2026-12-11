"""The bundled Unicode data and character lookups shared by every step."""

from __future__ import annotations

import json
import unicodedata
from bisect import bisect_right
from functools import lru_cache
from importlib import resources

# --- data -------------------------------------------------------------------


@lru_cache(maxsize=None)
def _data() -> dict:
    text = resources.files(__package__).joinpath("data.json").read_text(encoding="utf-8")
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



_JOINER_SCRIPTS = frozenset(
    {
        "Arabic", "Syriac", "Thaana", "Nko", "Mongolian", "Devanagari", "Bengali",
        "Gurmukhi", "Gujarati", "Oriya", "Tamil", "Telugu", "Kannada", "Malayalam",
        "Sinhala", "Khmer", "Myanmar", "Tibetan",
    }
)


def _is_ignorable(ch: str) -> bool:
    return _ignorable().get(ord(ch)) is True


def _is_emoji(ch: str) -> bool:
    return unicodedata.category(ch) == "So" or 0x1F3FB <= ord(ch) <= 0x1F3FF
