# targa-unmask

[![Tests](https://github.com/targaxyz/targa-unmask/actions/workflows/test.yml/badge.svg)](https://github.com/targaxyz/targa-unmask/actions/workflows/test.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://github.com/targaxyz/targa-unmask)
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

Zero dependencies, Python 3.10 and up, fully typed.

## Install

```sh
pip install git+https://github.com/targaxyz/targa-unmask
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
```

## API

| Function | What it returns |
|---|---|
| `unmask(text, *, leet=False, accents=True, lower=True)` | Plain lower-case text for matching, with the tricks undone and whitespace collapsed. Not for display. |
| `contains(text, words)` | The words or phrases from `words` found in `text` as whole words, tolerant of every trick above. In your order, as you passed them. |
| `tricks(text)` | The set of tricks used: `"invisible"`, `"styled"`, `"spaced"`, `"mixed_script"`, `"leet"`. |
| `TRICKS` | All trick names. |
| `UNICODE_VERSION` | Version of the bundled script and confusables data. |

`unmask` reads leetspeak only with `leet=True`, because it also changes
ordinary words that contain digits ("covid19" becomes "covidig"). `contains`
does not need it: it lets "3" stand for "e" while matching each word, so
"fr33" matches "free" and "covid19" stays as it is.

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

Made by [Targa](https://targa.dev), the Telegram anti-spam bot that protects whole groups.
