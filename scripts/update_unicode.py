#!/usr/bin/env python3
"""Rebuild src/targa_unmask/data.json from the Unicode Character Database.

Usage:
    python scripts/update_unicode.py            # Unicode 18.0.0
    python scripts/update_unicode.py 18.0.0     # a specific version

Downloads Scripts.txt, PropertyValueAliases.txt, DerivedCoreProperties.txt,
UnicodeData.txt and the UTS #39 confusables.txt from unicode.org and writes one
compact JSON file. The JavaScript port builds its data from this same file.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "src" / "targa_unmask" / "data.json"
BASE = "https://www.unicode.org/Public"

# Alphabets whose letters pass for one another. Only these are folded.
LOOKALIKE_SCRIPTS = ("Latin", "Cyrillic", "Greek", "Armenian", "Cherokee", "Lisu")


def fetch(url: str) -> str:
    print(f"fetching {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "targa-unmask-update"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8")


def rows(text: str) -> list[list[str]]:
    out = []
    for line in text.splitlines():
        body = line.split("#", 1)[0].strip().lstrip("﻿")
        if body:
            out.append([f.strip() for f in body.split(";")])
    return out


def span(field: str) -> tuple[int, int]:
    lo, _, hi = field.partition("..")
    return int(lo, 16), int(hi or lo, 16)


def pack(items: list[tuple[int, int, str]]) -> str:
    """Sorted ranges, neighbours with the same value merged: "lo-hi:value,..." in hex."""
    items.sort()
    merged: list[list] = []
    for lo, hi, v in items:
        if merged and merged[-1][1] + 1 == lo and merged[-1][2] == v:
            merged[-1][1] = hi
        else:
            merged.append([lo, hi, v])
    out = []
    for lo, hi, v in merged:
        key = f"{lo:x}" if lo == hi else f"{lo:x}-{hi:x}"
        out.append(key if v == "" else f"{key}:{v}")
    return ",".join(out)


def main() -> None:
    version = sys.argv[1] if len(sys.argv) > 1 else "18.0.0"
    ucd = f"{BASE}/{version}/ucd"
    scripts_txt = fetch(f"{ucd}/Scripts.txt")
    core_txt = fetch(f"{ucd}/DerivedCoreProperties.txt")
    data_txt = fetch(f"{ucd}/UnicodeData.txt")
    conf_txt = fetch(f"{BASE}/{version}/security/confusables.txt")

    names: list[str] = []
    script_of: dict[int, str] = {}
    script_items = []
    for r in rows(scripts_txt):
        if r[1] not in names:
            names.append(r[1])
        lo, hi = span(r[0])
        script_items.append((lo, hi, f"{names.index(r[1]):x}"))
        if r[1] in LOOKALIKE_SCRIPTS:
            for cp in range(lo, hi + 1):
                script_of[cp] = r[1]

    ignorable = [(*span(r[0]), "") for r in rows(core_txt) if r[1] == "Default_Ignorable_Code_Point"]

    letters: dict[int, str] = {}  # code point -> general category, letters only
    unames: dict[int, str] = {}
    for line in data_txt.splitlines():
        f = line.split(";")
        cp = int(f[0], 16)
        if f[2].startswith("L"):
            letters[cp] = f[2]
            unames[cp] = f[1]

    # Letters of the look-alike alphabets whose UTS #39 prototype is a single
    # character: Cyrillic "а" -> "a", Greek "ο" -> "o", Cherokee "Ꭺ" -> "A".
    protos = []
    for r in rows(conf_txt):
        src = int(r[0], 16)
        dst = [int(c, 16) for c in r[1].split()]
        if len(dst) == 1 and src in letters and src in script_of and dst[0] != src:
            protos.append(f"{src:x}:{dst[0]:x}")

    # Latin small capitals have no prototype in confusables.txt but read as
    # plain letters: "ᴀ" (LATIN LETTER SMALL CAPITAL A) -> "a".
    small_caps = []
    for cp, name in sorted(unames.items()):
        m = re.fullmatch(r"LATIN (?:LETTER SMALL CAPITAL|SMALL CAPITAL LETTER) ([A-Z])", name)
        if m and script_of.get(cp) == "Latin":
            small_caps.append(f"{cp:x}:{ord(m.group(1).lower()):x}")

    out = {
        "unicode": version,
        "lookalike_scripts": list(LOOKALIKE_SCRIPTS),
        "script_names": names,
        "scripts": pack(script_items),
        "ignorable": pack(ignorable),
        "protos": ",".join(protos),
        "small_caps": ",".join(small_caps),
    }
    OUT.write_text(json.dumps(out, ensure_ascii=True, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT}: {len(protos)} prototypes, {len(small_caps)} small capitals")


if __name__ == "__main__":
    main()
