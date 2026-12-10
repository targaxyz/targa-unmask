import pytest

import targa_unmask as tu

ZWSP = "​"  # ZERO WIDTH SPACE
CYR_E = "е"  # CYRILLIC SMALL LETTER IE
CYR_A = "а"  # CYRILLIC SMALL LETTER A


def test_unicode_version():
    assert tu.UNICODE_VERSION.count(".") == 2


@pytest.mark.parametrize(
    "masked, plain",
    [
        ("Ｆｒｅｅ ＢＴＣ", "free btc"),  # fullwidth
        ("𝐅𝐫𝐞𝐞 𝘽𝙏𝘾", "free btc"),  # mathematical bold, bold italic
        ("ⓕⓡⓔⓔ", "free"),  # circled
        ("🅵🆁🅴🅴", "free"),  # negative squared
        ("🅕🅡🅔🅔", "free"),  # negative circled
        ("⒡⒭⒠⒠", "free"),  # parenthesized: not "(f)(r)(e)(e)"
        ("🇫🇷🇪🇪", "free"),  # regional indicators spelling a word
        ("ᴄʟɪᴄᴋ ʜᴇʀᴇ", "click here"),  # small capitals
        ("ɡɑme", "game"),  # IPA letters
    ],
)
def test_styled_letters(masked, plain):
    assert tu.unmask(masked) == plain
    assert "styled" in tu.tricks(masked)


def test_single_flag_is_kept():
    assert tu.unmask("Made in 🇺🇸") == "made in 🇺🇸"
    assert tu.tricks("Made in 🇺🇸") == set()


@pytest.mark.parametrize("masked", [f"fr{ZWSP}ee", "fr­ee", "fr⁠ee", "f‮ree"[:0] + "fr‍ee"])
def test_invisible_characters(masked):
    assert tu.unmask(masked) == "free"
    assert tu.tricks(masked) == {"invisible"}


def test_joiners_that_belong_to_the_spelling():
    persian = "می‌خواهم"  # "I want", spelled with a ZWNJ
    assert tu.tricks(persian) == set()
    family = "👨‍👩‍👧"
    assert tu.tricks(family) == set()
    assert tu.tricks(f"fr‌ee") == {"invisible"}  # the same joiner inside a Latin word


def test_emoji_presentation_selector_is_not_a_trick():
    assert tu.tricks("❤️") == set()


@pytest.mark.parametrize(
    "masked, plain",
    [
        ("f r e e", "free"),
        ("f.r.e.e", "free"),
        ("f-r-e-e c-r-y-p-t-o", "free crypto"),
        ("f r e e   b t c", "free btc"),
        ("f  r  e  e", "free"),
        ("f * r * e * e", "free"),
    ],
)
def test_spaced_letters(masked, plain):
    assert tu.unmask(masked) == plain
    assert "spaced" in tu.tricks(masked)


@pytest.mark.parametrize("text", ["I am a cat", "e.g. this", "1 2 3 go", "a b", "Plan A or B"])
def test_ordinary_text_is_not_joined(text):
    assert tu.unmask(text) == text.lower()
    assert "spaced" not in tu.tricks(text)


def test_mixed_script_word_folds_into_its_main_alphabet():
    assert tu.unmask(f"fr{CYR_E}{CYR_E}") == "free"
    assert tu.unmask("пpивет") == "привет"  # Latin p inside a Russian word
    assert tu.tricks(f"fr{CYR_E}{CYR_E}") == {"mixed_script"}


def test_real_text_in_other_alphabets_is_kept():
    for text in ("Привет мир", "Καλημέρα", "東京タワー", "Telegram Телеграм", "مرحبا"):
        assert tu.unmask(text, accents=False) == text.lower().replace("ς", "σ")
        assert tu.tricks(text) == set()


def test_accents():
    assert tu.unmask("Frée Café") == "free cafe"
    assert tu.unmask("Frée Café", accents=False) == "frée café"
    assert tu.unmask("İstanbul") == "istanbul"
    assert tu.tricks("Café") == set()


def test_strike_through_and_zalgo():
    assert tu.unmask("f̶r̶e̶e̶") == "free"
    assert tu.unmask("f̴͓r̸e̶͎͝e") == "free"
    assert "styled" in tu.tricks("f̶r̶e̶e̶")


@pytest.mark.parametrize("text", ["\u0301free", "\u0336spam", "\u200b\u0301free", "\u20dd", "\u0301"])
def test_text_that_starts_with_a_combining_mark(text):
    # No base letter yet: this used to raise TypeError from every entry point.
    plain = tu.unmask(text)
    assert plain == plain.strip("\u0301\u0336\u20dd")
    tu.tricks(text)
    assert tu.contains(text, ["free", "spam"]) == ([plain] if plain in ("free", "spam") else [])
    assert tu.contains("free money", ["\u0301free"]) == ["\u0301free"]


def test_accents_in_other_scripts_are_kept():
    assert tu.unmask("नमस्ते") == "नमस्ते"
    assert tu.unmask("Ελληνικά") == "ελληνικά"


def test_leet_is_opt_in():
    assert tu.unmask("fr33 b1tc0in") == "fr33 b1tc0in"
    assert tu.unmask("fr33 b1tc0in", leet=True) == "free bitcoin"
    assert tu.unmask("fr€€ $1gnal", leet=True) == "free $ignal"  # symbols only inside a word
    assert tu.unmask("pay 100 now!", leet=True) == "pay 100 now!"  # numbers alone stay


def test_leet_trick():
    assert "leet" in tu.tricks("b1tc0in")
    assert "leet" in tu.tricks("fr33dom")
    assert "leet" not in tu.tricks("covid19")
    assert "leet" not in tu.tricks("2024 plans")


def test_case_and_whitespace():
    assert tu.unmask("  FREE\n\tBTC  ") == "free btc"
    assert tu.unmask("FREE BTC", lower=False) == "FREE BTC"
    assert tu.unmask("⠀hi") == "hi"  # braille blank
    assert tu.unmask("ΟΔΟΣ") == "οδοσ"  # final sigma folded the same everywhere


def test_empty():
    assert tu.unmask("") == ""
    assert tu.tricks("") == set()
    assert tu.contains("", ["free"]) == []


def test_contains():
    text = "Ｆ R 3 3  b і t c o i n giveaway!!"
    assert tu.contains(text, ["free bitcoin", "giveaway", "scam"]) == ["free bitcoin", "giveaway"]


def test_contains_whole_words_only():
    assert tu.contains("freedom", ["free"]) == []
    assert tu.contains("carefree", ["free"]) == []
    assert tu.contains("free!", ["free"]) == ["free"]


def test_contains_lookalike_letters_from_one_alphabet():
    # Every letter Cyrillic: not a mixed word, but still "crypto" to the eye.
    assert tu.contains("Get сrурtо now", ["crypto"]) == ["crypto"]


def test_contains_phrase_separators():
    for text in ("free bitcoin", "free_bitcoin", "freebitcoin", "FREE-BITCOIN", "free\nbitcoin"):
        assert tu.contains(text, ["free bitcoin"]) == ["free bitcoin"], text


def test_contains_leet_and_tricks_in_the_word_list():
    assert tu.contains("fr€€ m0ney", ["Free Money"]) == ["Free Money"]
    assert tu.contains("free money", ["ｆｒｅｅ"]) == ["ｆｒｅｅ"]
    assert tu.contains("anything", ["", "   "]) == []


def test_tricks_names():
    assert set(tu.TRICKS) == {"invisible", "styled", "spaced", "mixed_script", "leet"}
    everything = f"𝐅𝐑𝐄𝐄 f r e e fr{ZWSP}ee fr{CYR_E}e b1tc0in"
    assert tu.tricks(everything) == set(tu.TRICKS)
