# Changelog

All notable changes to this package. Versions follow [semantic versioning](https://semver.org).

## 0.2.0 (2026-12-11)

`unmask`, `contains` and `tricks` give the same answers as in 0.1.1.

- `findings(text)` and `findings_with(text, options)`: each disguised word as a
  `Finding` (from the new dependency targa-finding) with the trick as its
  label, the plain word, its span in the original, a confidence and reasons
  with stable codes; the same output as the Rust crate targa-unmask 0.2
- `unmask_mapped(text, options)`: the unmasked text with `original_span()`
  back to what was written
- `Options`, with the new switches `split_letters`, `tags`, `emoji_letters`,
  `leet_in_context` and `strike_through`, and `Options.thorough()`;
  `unmask(text, options)` accepts one
- Zero-width joiners after a long run of invisible characters no longer take
  quadratic time

## 0.1.1 (2026-12-10)

- Text that starts with a combining mark no longer raises

## 0.1.0 (2026-12-08)

- targa-unmask 0.1.0: undo zero-width, spaced-out, styled, mixed-alphabet and leetspeak tricks
