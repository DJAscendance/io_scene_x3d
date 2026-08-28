<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Importer regression tests

Headless tests for the Web3D X3D/VRML2 extension. Run from the repository root:

```bash
blender --background --factory-startup --python tests/run_tests.py
```

Exit status is `0` when every test passes and `1` otherwise, so the command can be
used directly as a CI step.

To prove the runner actually detects failures, append `--self-test`. That registers
one extra case that always fails; the run should report `FAIL test_self_test_sentinel`
and exit `1`:

```bash
blender --background --factory-startup --python tests/run_tests.py -- --self-test
```

## How it works

The extension is loaded straight out of `source/` under a private module name, so
nothing is installed into your Blender configuration and `--factory-startup` keeps
your preferences out of the run. Every path is derived from the test file's own
location, so the suite is independent of where the repository is checked out.

`sys.dont_write_bytecode` is set before the extension is imported. Blender ignores the
`PYTHONDONTWRITEBYTECODE` environment variable, so without this the checkout collects
`__pycache__` directories.

Tested against Blender 5.2.0 LTS. The manifest's minimum is 4.2.0.

## Fixtures

All fixtures in `fixtures/` are synthetic and authored for this project — no
third-party or archive content is committed here.

| Fixture | Purpose |
|---|---|
| `01_single_line_string.wrl` | Control: ordinary one-line quoted strings still parse |
| `02_multiline_string_over_guard.wrl` | A legal quoted string spanning 8 physical lines |
| `03_multiline_string_long.wrl` | A legal quoted string spanning ~48 physical lines, so that merely raising a fixed line budget does not make the suite pass |
| `04_multiline_string_unterminated.wrl` | Malformed on purpose: the string is never closed before EOF |
| `05_smoke.x3d` | XML-encoding smoke test, proving the X3D path is unaffected by classic-syntax changes |
| `06_multiline_string_escaped_quotes.wrl` | Escaped quotes and an escaped backslash inside a multiline string; carries an **odd** number of escaped quotes so a parity regression cannot cancel out |

## A note on the unterminated fixture

Fixture `04` is **not** currently rejected, and the suite does not claim it is.

`vrmlFormat()` discards the opening quote of a string that never closes, so the file
never reaches the continuation loop in `__parse()`. It is parsed as ordinary words and
imported without complaint — the malformed string is silently accepted and discarded.
**That preprocessor behaviour is a separate known defect** and is deliberately left
alone here. A passing `test_unterminated_string_does_not_raise_index_error` is not
evidence that unterminated input is handled correctly; it only shows the importer
terminates rather than hanging and never surfaces a bare `IndexError`.

`test_unterminated_string_at_eof_is_controlled` is the test that actually exercises the
corrected continuation-loop EOF path, and the one that distinguishes pristine from
patched behaviour. It drives the loop directly because no real file can reach it.

## A note on the escaped-quote fixture

The escaped quotes in fixture `06` are deliberately **odd** in number. With an even
count, breaking escape handling would flip parity twice and cancel out, leaving the
test green against a genuinely broken parser.

Geometry assertions alone are also insufficient: a mis-terminated string corrupts the
Script body while leaving the following `Shape` intact. The test therefore parses the
fixture and asserts on the `url` field value itself, checking that `\"` resolves to `"`
and `\\` to a single backslash. Verified by mutation: disabling escape skipping in
`vrml_find_quote()` turns this test red.
