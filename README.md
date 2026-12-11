# targa-unmask

[![Tests](https://github.com/targaxyz/targa-unmask-py/actions/workflows/test.yml/badge.svg)](https://github.com/targaxyz/targa-unmask-py/actions/workflows/test.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://github.com/targaxyz/targa-unmask-py)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Undo the text tricks that hide words from a spam filter, in Python.

Spammers write "ｆｒｅｅ", "f r e e", "fr​ee" (with a zero-width space inside),
"frее" (with a Cyrillic "е"), "🅵🆁🅴🅴" or "fr33" so a keyword filter never
sees "free". This library turns all of these back into plain text, finds your
words in it, and tells you which tricks a message used:

- **Invisible characters**: zero-width spaces and joiners, soft hyphens,
  bidi controls and other characters that render as nothing. Joiners that
  Persian, Hindi and similar scripts or emoji sequences need are not counted
  as tricks.
- **Spaced-out letters**: "f r e e", "f.r.e.e", "f-r-e-e" are joined.
- **Styled letters**: fullwidth, mathematical bold and italic, circled,
  squared, parenthesized, small capitals and emoji letters become plain.
- **Mixed alphabets**: in a word that mixes look-alike alphabets, the odd
  letters are folded into the word's main one ("frее" becomes "free",
  "пpивет" with a Latin "p" becomes "привет").
- **Leetspeak**: digits and symbols standing in for letters ("fr33", "b1tc0in").
- **Accents and strike-through**: "frée", "f̶r̶e̶e̶" and stacked marks.
- **Hidden tag text** (with `Options(tags=True)`): text written in invisible
  Unicode tag characters is decoded.

`findings()` lists each disguised word with where it is, how sure the tool is
and why, in the result type shared by the Targa tools
([targa-finding](https://github.com/targaxyz/targa-finding-py)).

Pure Python 3.10 and up, fully typed, one small dependency (targa-finding).

## Install

```sh
pip install targa-unmask
```

## Example

```python
import targa_unmask as tu

msg = "Ｆ R 3 3  b і t c o i n   g i v e a w a y"   # fullwidth, leet, Cyrillic і, spacing

tu.unmask(msg)                        # 'fr33 bitcoin giveaway'
tu.unmask(msg, leet=True)             # 'free bitcoin giveaway'
tu.contains(msg, ["free bitcoin", "giveaway", "loan"])   # ['free bitcoin', 'giveaway']
tu.tricks(msg)                        # {'styled', 'spaced', 'mixed_script'}

tu.unmask("frее 🅲🆁🆈🅿🆃🅾 fr​ee")   # 'free crypto free'

for f in tu.findings("Сlaim your f-r-e-e b1tc01n5"):
    print(f.label, f.value, f.confidence, f.reasons[0].code)
# mixed_script claim high mixed_scripts
# spaced free medium spaced_letters
# leet bitcoins low leetspeak
```

## API

| Function | What it returns |
|---|---|
| `unmask(text, options=None, *, leet=False, accents=True, lower=True)` | Plain lower-case text for matching, with the tricks undone and whitespace collapsed. Not for display. Pass an `Options` for the wider switches. |
| `unmask_mapped(text, options=None)` | An `Unmasked`: `.text` is what `unmask` returns, and `.original_span(start, end)` turns a range of it (code points) into the `Span` of the original text it came from. |
| `findings(text)` | Every disguised word as a `Finding`, with `Options.thorough()`. |
| `findings_with(text, options)` | The same for your own `Options`. |
| `contains(text, words)` | The words or phrases from `words` found in `text` as whole words, tolerant of every trick above. In your order, as you passed them. |
| `tricks(text)` | The set of tricks used: `"invisible"`, `"styled"`, `"spaced"`, `"mixed_script"`, `"leet"`. |
| `Options` | The switches below. `Options.thorough()` turns on every switch that widens coverage; `options.replace(lower=False)` changes one. |
| `Finding`, `Kind`, `Confidence`, `Span`, `Reason` | Re-exported from [targa-finding](https://github.com/targaxyz/targa-finding-py). |
| `TRICKS` | All trick names. |
| `UNICODE_VERSION` | Version of the bundled script and confusables data. |

`unmask` reads leetspeak only with `leet=True`, because it also changes
ordinary words that contain digits ("covid19" becomes "covidig"). `contains`
does not need it: it lets "3" stand for "e" while matching each word, so
"fr33" matches "free" and "covid19" stays as it is.

## Findings

```python
text = "Сlaim your f-r-e-e coins"
u = tu.unmask_mapped(text)
at = u.text.index("free")
u.original_span(at, at + 4).slice(text)   # 'f-r-e-e'

f = tu.findings(text)[0]
f.to_dict()
# {'kind': 'disguise', 'label': 'mixed_script', 'value': 'claim',
#  'span': {'start': 0, 'end': 6}, 'confidence': 'high',
#  'reasons': [{'code': 'mixed_scripts', 'detail': 'Cyrillic С (U+0421) inside a Latin word'}]}
```

Each finding has:

- `kind`: always `Kind.DISGUISE`;
- `label`: the trick, `"invisible"`, `"styled"`, `"spaced"`, `"mixed_script"`,
  `"leet"`, or `"tags"` for text hidden in tag characters. When a word uses
  several tricks, the label is the one the tool is surest of;
- `value`: the plain word as it stands in the unmasked text (empty for
  invisible characters between words);
- `span`: where the word is in your text, separators and invisible
  characters included. `span.start`/`span.end` count code points
  (`text[span.start:span.end]`); `span.to_dict()` gives UTF-8 bytes, as the
  Rust crate does;
- `confidence`: `HIGH` when honest text almost never looks like this
  ("frее" with a Cyrillic "е", a zero-width space inside a Latin word), `LOW`
  when it often does (one leetspeak digit, accents, a lone phonetic letter);
- `reasons`: one for each trick, with a stable `code`
  (`invisible_inside_word`, `soft_hyphen`, `invisible_run`,
  `invisible_character`, `bidi_override`, `fullwidth_letters`,
  `styled_letters`, `enclosed_letters`, `small_capitals`,
  `lookalike_latin_letters`, `strike_through`, `stacked_marks`,
  `spaced_letters`, `mixed_scripts`, `leetspeak`, `tag_characters`) and a
  sentence that names the characters.

Ordinary writing gives nothing above `LOW`: accents, flags, the joiners
Persian and Hindi need, initials ("J. R. R. Tolkien"), versions, prices,
"covid19". On the Rust crate's corpora this package gives the same results:
none of 457 ordinary lines above `LOW`; 441 of 472 disguised lines caught
(93.4%), 363 at medium or high (76.9%).

## Options

| Switch | Default | What it does |
|---|---|---|
| `leet` | off | Read digits and symbols inside words as letters everywhere ("covid19" becomes "covidig" too). |
| `accents` | on | Drop accents and other marks on Latin letters. |
| `lower` | on | Lower-case, and fold mixed alphabets inside a word. |
| `split_letters` | off | Join letters split by any mix of separators ("f.r-e_e", one per line), but not lists ("a b c d"), stutters, initials, abbreviations ("U.S.A.") or arithmetic ("a*x+b*y"). Needs four or more single characters. |
| `tags` | off | Decode text hidden in Unicode tag characters instead of dropping it; subdivision flags stay flags. |
| `emoji_letters` | off | A lone regional indicator, squared words (🆓 is "free"), circled digits (❶ is "1"), and ⭕ ❌ 💲 © ® between two letters read as letters. |
| `leet_in_context` | off | Read leetspeak only where the context shows it ("b1tc0in", "fr33"); numbers, versions, "mp3", "covid19", hex, mixed case, links and a few everyday names stay. |
| `strike_through` | off | Drop a strike-through in every script, not only Latin ("б̶о̶н̶у̶с̶" becomes "бонус"). |

The new switches are off by default, so `unmask` gives the answers it gave
in 0.1. `Options.thorough()` turns them all on; `findings()` uses it.

## In a Telegram bot

Match a word list against every message, whatever it is wrapped in. With
[aiogram](https://aiogram.dev):

```python
import targa_unmask as tu
from aiogram import F, Router

BLOCKED = ["free crypto", "airdrop", "dm me", "investment opportunity"]
router = Router()

@router.message(F.text | F.caption)
async def screen(message):
    text = message.text or message.caption
    if tu.contains(text, BLOCKED):
        await message.delete()
```

`tricks()` is a signal of its own: ordinary messages rarely spell words out
letter by letter or hide zero-width spaces inside them. Use it to send a
message for review rather than to delete it on its own.

## Limits

- It undoes tricks; it does not decide what is spam. You choose the words
  and what to do with a match.
- The output is for matching. It drops case and accents and may change
  ordinary text: "U S A" becomes "usa", two flags side by side such as
  "🇺🇸🇬🇧" become "usgb" (a single flag is kept).
- Mixed-alphabet folding works inside one word. A word written entirely in
  another alphabet ("сrурtо", all Cyrillic) is left as it is by `unmask`,
  because real Russian, Greek or Armenian text must stay intact; `contains`
  still matches it against a Latin word.
- Only Latin, Cyrillic, Greek, Armenian, Cherokee and Lisu letters are
  folded, using Unicode's confusables data. Look-alikes from other scripts,
  pictures of text and words split across several messages are out of scope.
- Accents are dropped only on Latin letters. Marks in other scripts are part
  of the spelling and are kept.
- Spaced-out letters are joined when three or more single characters are
  separated by the same separator and at least two of them are letters.
- Leetspeak covers the common substitutions (0 o, 1 i, 3 e, 4 a, 5 s, 7 t,
  8 b, 9 g, @ a, $ s, ! i, | l, € e), not every variant.
- Styled-letter folding uses Python's own Unicode tables (`unicodedata`),
  so very new characters depend on your Python version.
- Every function takes time linear in the length of the text, whatever it
  holds (long runs of separators, combining marks, invisible characters),
  and never raises on any string. There is no length limit of its own: about
  20,000 characters of the worst input take well under a second per call, so
  cut what you pass to the size of the field you check (a message, a bio).
- Findings follow the Rust crate targa-unmask 0.2 exactly; the tests replay
  more than 4,000 lines against its recorded output.

## Alternatives

- [Unidecode](https://pypi.org/project/Unidecode/) and
  [anyascii](https://pypi.org/project/anyascii/): transliterate any text to
  ASCII. The right choice for slugs and search keys; they also turn real
  Russian or Chinese into Latin letters, which a filter usually does not want,
  and do not handle spacing or leetspeak.
- [better-profanity](https://pypi.org/project/better-profanity/): a
  profanity filter with its own word list and leetspeak variants. Choose it
  when you want a ready-made swear-word filter.
- [decancer-py](https://pypi.org/project/decancer-py/): Python bindings for
  the Rust library decancer, which turns styled and confusable text into
  plain text. A good fit when you want that one cleaning step with a
  compiled core.
- This library: no dependencies, keeps real text in other alphabets intact,
  handles spacing, invisible characters and leetspeak, and tells you which
  tricks were used.

## Unicode data

`src/targa_unmask/data.json` is built from the Unicode Character Database and
UTS #39 confusables, **Unicode version 18.0.0** (scripts, default-ignorable
code points, single-letter confusable prototypes and Latin small capitals),
© Unicode, Inc., used under the Unicode License v3 ([LICENSE-UNICODE](LICENSE-UNICODE)).
To refresh it: `python scripts/update_unicode.py 18.0.0 && pytest`.

## Development

```sh
python -m venv .venv
.venv/bin/pip install -e '.[test]'
.venv/bin/pytest
```

## License

MIT, see [LICENSE](LICENSE). Unicode data under the Unicode License v3, see
[LICENSE-UNICODE](LICENSE-UNICODE).

Built and used by [Targa](https://targa.dev)
