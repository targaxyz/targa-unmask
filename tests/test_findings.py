"""unmask_mapped, findings and Options: the Rust crate's examples, its corpora,
a parity check against outputs exported from the Rust crate, and inputs built
to be slow."""

import itertools
import json
import time
from pathlib import Path

import pytest

import targa_unmask as tu
from targa_unmask import Confidence, Kind, Options, Span

HERE = Path(__file__).parent


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


# --- examples from the Rust crate's documentation ------------------------------


def test_options():
    assert Options() == Options(leet=False, accents=True, lower=True)
    assert tu.unmask("Fr33 Café", Options()) == "fr33 cafe"
    assert tu.unmask("Fr33 Café", Options(leet=True, accents=False, lower=False)) == "Free Café"
    msg = "f_r-e.e b1tc0in 🆓 on v1.2.3, a b c"
    assert tu.unmask(msg, Options()) == "f_r-e.e b1tc0in 🆓 on v1.2.3, abc"
    assert tu.unmask(msg, Options.thorough()) == "free bitcoin free on v1.2.3, a b c"
    assert Options.thorough().replace(lower=False).lower is False
    with pytest.raises(TypeError):
        tu.unmask("x", {"leet": True})  # type: ignore[arg-type]


def test_split_letters():
    wide = Options(split_letters=True)
    assert tu.unmask("f.r-e_e", Options()) == "f.r-e_e"
    assert tu.unmask("f.r-e_e", wide) == "free"
    assert tu.unmask("f\nr\ne\ne", wide) == "free"
    assert tu.unmask("a b c", Options()) == "abc"
    assert tu.unmask("a b c", wide) == "a b c"
    assert tu.unmask("J. R. R. Tolkien, U.S.A.", wide) == "j. r. r. tolkien, u.s.a."
    assert tu.unmask("и я в кино", wide) == "и я в кино"


def test_tags():
    msg = "hi\U000e0066\U000e0072\U000e0065\U000e0065"
    assert tu.unmask(msg) == "hi"
    assert tu.unmask(msg, Options(tags=True)) == "hi free"
    england = "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f"
    assert tu.unmask(england, Options(tags=True)) == "\U0001f3f4"


def test_emoji_letters():
    emoji = Options(emoji_letters=True)
    assert tu.unmask("🆓 ❶ s❌x") == "🆓 ❶ s❌x"
    assert tu.unmask("🆓 ❶ s❌x", emoji) == "free 1 sxx"
    assert tu.unmask("🇫 🇷 🇪 🇪", emoji) == "free"
    assert tu.unmask("🇺🇸🇬🇧") == "usgb"
    assert tu.unmask("🇺🇸🇬🇧", emoji) == "🇺🇸🇬🇧"


def test_leet_in_context():
    msg = "fr33 b1tc0in, covid19 v1.2.3 at 5pm for $100"
    assert tu.unmask(msg, leet=True) == "free bitcoin, covidig vi.2.3 at spm for $100"
    assert tu.unmask(msg, Options(leet_in_context=True)) == "free bitcoin, covid19 v1.2.3 at 5pm for $100"


def test_strike_through():
    struck = "б̶о̶н̶у̶с̶"
    assert tu.unmask(struck) == struck
    assert tu.unmask(struck, Options(strike_through=True)) == "бонус"


def test_unmask_mapped():
    original = "DM me: b​і​t c o i n  ɢɪᴠᴇᴀᴡᴀʏ"
    unmasked = tu.unmask_mapped(original)
    assert unmasked.text == "dm me: bit coin giveaway" == tu.unmask(original)
    at = unmasked.text.index("giveaway")
    assert unmasked.original_span(at, at + 8).slice(original) == "ɢɪᴠᴇᴀᴡᴀʏ"

    original = "Get ｆ.ｒ.ｅ.ｅ coins"
    unmasked = tu.unmask_mapped(original)
    at = unmasked.text.index("free")
    assert unmasked.original_span(at, at + 4).slice(original) == "ｆ.ｒ.ｅ.ｅ"


def test_original_span_edges():
    original = "pro​ﬁt is frеe"
    unmasked = tu.unmask_mapped(original)
    assert unmasked.text == "profit is free"
    assert unmasked.original_span(0, 6).slice(original) == "pro​ﬁt"
    # "f" alone is half of the ligature: the span covers the ligature.
    assert unmasked.original_span(3, 4).slice(original) == "ﬁ"
    assert unmasked.original_span(10, 14).slice(original) == "frеe"
    # Never raises: out-of-range input is cut to the text.
    assert unmasked.original_span(10, 999).slice(original) == "frеe"
    assert unmasked.original_span(999, 999) == Span.of(original, len(original), len(original))
    assert unmasked.original_span(-5, 2).slice(original) == "pr"
    assert unmasked.original_span(4, 2).is_empty
    assert tu.unmask_mapped("").original_span(0, 3) == Span.of("", 0, 0)
    # Offsets in the three units.
    original = "😀 Ｆｒｅｅ"
    unmasked = tu.unmask_mapped(original)
    span = unmasked.original_span(0, len(unmasked.text))
    assert (span.start, span.end, span.byte_start, span.byte_end, span.utf16_start, span.utf16_end) == (
        0, 6, 0, 17, 0, 7,
    )


def test_findings_example():
    text = "Сlaim your f-r-e-e b1tc01n5"
    found = tu.findings(text)
    assert [(f.label, f.value, f.confidence) for f in found] == [
        ("mixed_script", "claim", Confidence.HIGH),
        ("spaced", "free", Confidence.MEDIUM),
        ("leet", "bitcoins", Confidence.LOW),
    ]
    first = found[0]
    assert first.kind is Kind.DISGUISE
    assert first.span.slice(text) == "Сlaim"
    assert first.reasons[0].code == "mixed_scripts"
    assert first.reasons[0].detail == "Cyrillic С (U+0421) inside a Latin word"
    assert found[1].span.slice(text) == "f-r-e-e"
    assert tu.findings("frеe")[0].confidence is Confidence.HIGH
    # Ordinary writing gives nothing: accents, a flag, a Persian joiner,
    # initials, a version, a price.
    assert tu.findings("Café 🇺🇸 می‌خواهم J. R. R. Tolkien v1.2.3 $5 covid19") == []


def test_findings_with():
    found = tu.findings_with("a b c and fr33", Options())
    assert [(f.label, f.value, f.confidence) for f in found] == [("spaced", "abc", Confidence.LOW)]
    found = tu.findings_with("a b c and fr33", Options.thorough().replace(lower=False))
    assert [(f.label, f.value) for f in found] == [("leet", "free")]


def test_findings_json_shape():
    text = "fr​ee"
    (f,) = tu.findings(text)
    assert f.to_dict() == {
        "kind": "disguise",
        "label": "invisible",
        "value": "free",
        "span": {"start": 0, "end": 7},
        "confidence": "high",
        "reasons": [{"code": "invisible_inside_word", "detail": "zero-width space (U+200B) inside a word"}],
    }


def test_invisible_between_words_and_tags():
    found = tu.findings("hi ‮ there")
    assert [(f.label, f.value, f.reasons[0].code) for f in found] == [("invisible", "", "bidi_override")]
    text = "hi\U000e0066\U000e0072\U000e0065\U000e0065"
    (f,) = tu.findings(text)
    assert (f.label, f.value, f.confidence) == ("tags", "free", Confidence.HIGH)
    assert f.span.slice(text) == text[2:]


# --- parity with the Rust crate ----------------------------------------------------


def test_same_answers_as_the_rust_crate():
    """Inputs: the Rust crate's vectors and corpora and the names, headlines,
    bios and links of the targa-profile corpora. Outputs exported from
    targa-unmask 0.2.0 (Rust)."""
    rows = load("rust_expected.json")["rows"]
    assert len(rows) > 4000
    mismatches = []
    thorough = Options.thorough()
    for row in rows:
        s = row["s"]
        mapped = tu.unmask_mapped(s, thorough)
        spans = []
        at = 0
        for word in mapped.text.split(" "):
            span = mapped.original_span(at, at + len(word))
            spans.append([span.byte_start, span.byte_end])
            at += len(word) + 1
        got = {
            "default": tu.unmask(s),
            "thorough": mapped.text,
            "spans": spans,
            "findings": [f.to_dict() for f in tu.findings(s)],
            "findings_default": [f.to_dict() for f in tu.findings_with(s, Options())],
        }
        for key, value in got.items():
            if value != row[key]:
                mismatches.append((key, s))
        if tu.unmask_mapped(s).text != tu.unmask(s):
            mismatches.append(("mapped_default", s))
    assert mismatches == []


def test_findings_round_trip_through_json():
    text = "Сlaim your f-r-e-e b1tc01n5 😀 fr​ee"
    for f in tu.findings(text):
        assert type(f).from_dict(json.loads(json.dumps(f.to_dict())), text) == f


# --- the Rust crate's corpora ---------------------------------------------------------


def test_ordinary_lines_raise_no_alarm():
    lines = load("data/innocent.json")["lines"]
    assert len(lines) >= 300
    alarms = [line for line in lines if any(f.confidence >= Confidence.MEDIUM for f in tu.findings(line))]
    assert alarms == []


def test_disguised_lines_are_caught():
    rows = load("data/disguised.json")["rows"]
    caught = sure = 0
    for row in rows:
        labels = [row["label"], *row.get("also", [])]
        hits = [f.confidence for f in tu.findings(row["s"]) if f.value == row["value"] and f.label in labels]
        if hits:
            caught += 1
            if max(hits) >= Confidence.MEDIUM:
                sure += 1
    # The Rust crate's floors: 92% caught, 75% at medium or high.
    assert 100 * caught / len(rows) >= 92.0
    assert 100 * sure / len(rows) >= 75.0


@pytest.mark.parametrize("name, options", [
    ("plain", Options()),
    ("leet", Options(leet=True)),
    ("accents", Options(accents=False)),
    ("case", Options(lower=False)),
])  # fmt: skip
def test_vectors_through_the_mapped_path(name, options):
    """The 0.1 answers, recorded in vectors.json, through unmask_mapped too."""
    for row in load("vectors.json")["rows"]:
        assert tu.unmask(row["s"], options) == row[name]
        assert tu.unmask_mapped(row["s"], options).text == row[name]


# --- inputs built to be slow or to break things -----------------------------------------

N = 20_000


def cycle(unit):
    return "".join(itertools.islice(itertools.cycle(unit), N))


PATHOLOGICAL = [
    " " * N,
    cycle(".-_*·•|/\\~+ "),
    "a" + "-" * N + "b",
    cycle("a b "),
    cycle("a.b-c d_e*"),
    cycle("a ") + "bc",
    "́" * N,
    "a" + "́" * N,
    cycle("̴̖́⃝"),
    "α" + cycle("̖́"),
    "​" * N,
    "‍" * N,
    "a" + cycle("‌‍"),
    "م" + cycle("‌َ‍"),
    cycle("👨‍"),
    cycle("‮‭⁦⁩"),
    "🇫" * N,
    cycle("🅵⒡ⓕ🄵"),
    "ﷺ" * (N // 10),
    cycle("aаαaа"),
    cycle("@$!|€"),
    cycle("Σς'"),
    cycle("\U000e0066\U000e0072\U000e0065\U000e0065"),
    cycle("\U0001f3f4\U000e0067\U000e0062\U000e007f"),
    "\U000e007f" * N,
    "🆓" * (N // 4),
    cycle("a\nb\r\n"),
    cycle("a b  c   d    "),
    cycle("a.s.a.p. U.S.A. "),
    cycle("b1tc0in fr33 mp3 v1.2.3 "),
    cycle("a1b0"),
    "https://" + cycle("a1/b0."),
    cycle("ab­"),
    cycle(" ​⁠"),
    "ก" + cycle("ุ​") + "ก",
    "a" + cycle("́​") + "b",
    cycle("Zoomе "),
    "İ" * N,
    cycle("한각"),
    cycle("Ｆ R 3 3​  b і t c o i n 🅵̶ f.r.e.e "),
]


@pytest.mark.parametrize("text", PATHOLOGICAL, ids=range(len(PATHOLOGICAL)))
def test_pathological_inputs_take_linear_time(text):
    start = time.perf_counter()
    plain = tu.unmask(text)
    mapped = tu.unmask_mapped(text)
    assert mapped.text == plain
    assert mapped.original_span(0, len(mapped.text)).slice(text) is not None
    for f in tu.findings(text):
        assert f.span is not None and f.span.slice(text) is not None
    tu.tricks(text)
    # A quadratic step would take minutes at this length.
    assert time.perf_counter() - start < 20


def test_every_character_alone_and_after_a_letter():
    thorough = Options.thorough()
    for cp in itertools.chain(range(0x0, 0x3000), range(0x1F100, 0x1F200), range(0xE0000, 0xE0080)):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        c = chr(cp)
        for text in (c, "a" + c, c + "a"):
            assert tu.unmask_mapped(text).text == tu.unmask(text)
            for f in tu.findings_with(text, thorough):
                assert f.span.slice(text) is not None
