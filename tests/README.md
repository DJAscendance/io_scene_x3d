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
| `07_mfstring_many_entries.wrl` | A standards-valid **single-line** 70-entry MFString, ending with an empty string, an escaped backslash and an escaped quote |
| `08_animation_position_route.wrl` | A DEF'd `Transform` driven by a `PositionInterpolator` through a `ROUTE`, reaching the animation importer and its Blender Action construction |
| `10_use_def_valid.wrl` | Control: a DEF'd `Shape` reused by name later in the same file |
| `11_use_def_transform.wrl` | Control: the same reuse over a `Transform`, so the reused node carries children of its own |
| `12_use_undefined_dangling.wrl` | **Malformed on purpose**: `USE` names a DEF that is never declared, with valid geometry after it |
| `13_use_undefined_multiple.wrl` | **Malformed on purpose**: two separate unresolvable `USE` references with valid geometry between and after them |
| `14_use_forward_reference.wrl` | **Malformed on purpose**: a `USE` that precedes its own `DEF` |
| `15_use_undefined_sfnode_field.wrl` | **Malformed on purpose**: a `Script` whose `SFNode` field value is a dangling `USE`, beside a resolvable one — the corpus mechanism |
| `16_externproto_library.wrl` | PROTO library the `EXTERNPROTO` fixtures point at: `Marker` (a whole `Shape`) and `Panel` (a bare geometry node), both five points and one face |
| `17_externproto_standard_toplevel.wrl` | Control: `EXTERNPROTO` as a top-level protoStatement — the conforming placement |
| `18_externproto_standard_in_proto_body.wrl` | Control: `EXTERNPROTO` as a protoStatement inside a `PROTO` body — the other conforming placement |
| `19_externproto_glview_children_field.wrl` | **Non-conformant historical dialect on purpose**: GLView's `children EXTERNPROTO Marker [...]` written in an MFNode field position |
| `20_externproto_glview_geometry_field.wrl` | **Non-conformant historical dialect on purpose**: the same form in an SFNode field, `geometry EXTERNPROTO Panel [...]` |
| `21_externproto_extra_token_rejected.wrl` | **Malformed on purpose**: an extra token between the field name and the keyword — must stay rejected |
| `22_externproto_numeric_name_rejected.wrl` | **Malformed on purpose**: `3Marker` is not a valid nodeTypeId — must stay rejected |
| `23_ifs_facewise_normalindex.wrl` | **Non-conformant historical data on purpose**: `normalPerVertex TRUE` with a per-face `normalIndex` — the blaxxun avatar layout |
| `24_ifs_pervertex_normalindex.wrl` | Control: the same two quads with a real per-corner `normalIndex`, so custom split normals are applied |
| `25_vrml1_unsupported.wrl` | **A different language on purpose**: a valid VRML 1.0 world, here to be recognized and declined |
| `26_vrml2_control.wrl` | Control: the same square as `25`, written in VRML97 — must still import |
| `27_vrml1_header_in_body.wrl` | VRML97 that quotes the VRML 1.0 header in a comment and a string — must still import |
| `28_headerless.wrl` | No header at all, as historical files sometimes are — behaviour is preserved, not tightened |
| `29_vrml2_no_root_node.wrl` | **Holds no node on purpose**: VRML97 that fails to parse, used to pin the multi-file accounting boundary |
| `30_pixeltexture_short_hex.wrl` | A `PixelTexture` holding one value with its leading zeros dropped (`0x0`) — must decode as a pixel |
| `31_pixeltexture_rgba.wrl` | A four-plane `PixelTexture` whose values are eight digits wide — all four bytes must survive |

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

## A note on the many-entry MFString fixture

Fixture `07` is a real end-to-end regression, not a characterization case: it aborts
the importer outright before the fixed iteration budget was removed from
`vrml_count_quote()`, and imports cleanly afterwards.

Two details of its shape are load-bearing, and both are easy to lose by accident:

- **The list is on one physical line.** `vrmlFormat()` splits a list written one entry
  per line, and each of those short lines then carries only a pair or two of quotes —
  well under any ceiling. Reformatting this fixture across lines makes it pass against
  the unfixed parser and silently retires the regression.
- **A quoted `title` field precedes it.** That is what routes the long line through the
  node-classification path (`is_nodeline` / `getNodePreText`) that calls
  `vrml_count_quote()`. Without a preceding quoted field the same list imports fine even
  unfixed.

Measured against the parser as it stood before the fix, the boundary is exactly 64
entries passing and 65 failing, both at the helper and end to end.

`test_quote_count_handles_many_quoted_entries` covers the same boundary directly at the
helper. The two together are stronger than either alone: the helper test pins the
arithmetic, the fixture pins the importer behaviour a user would actually hit.

Prevalence, for honesty: the frozen 250-file sample corpus contained **no** file using
this formatting, and the largest count seen there in one call was four. The bug is
standards-valid and real, but was not common in that sample.

## A note on the gzip transport tests

Historical VRML is routinely stored gzip-compressed under an ordinary `.wrl` name.
`gzipOpen()` used to choose its reader from the file extension alone, so those files
were opened as text: the compressed bytes survived `surrogateescape` decoding as a
perfectly ordinary Python string, the parser found no nodes in it, and the operator
still returned `{'FINISHED'}` with an empty scene. It was a silent failure, not an
error — which is why it went unnoticed.

Three tests cover the fix:

- `test_gzip_compressed_wrl_imports` is the end-to-end regression. It imports the
  plain fixture, then a gzip-compressed copy still named `.wrl`, through
  `bpy.ops.import_scene.x3d()` and requires **every** geometry count to match.
  Comparing full summaries rather than asserting "non-zero" matters here: the plain
  result is checked to carry real geometry first, otherwise `0 == 0` would satisfy it.
- `test_gzip_compressed_x3dz_imports` is non-regression coverage for the one
  extension that already promised gzip. It passes both before and after the change.
- `test_file_opener_detects_gzip_by_content` pins the helper: content detection, plus
  empty, one-byte and two-byte inputs, since sniffing a magic number means reading a
  prefix a short file cannot supply.

**Compressed inputs are generated at run time, never committed.** `gzipped_fixture()`
compresses an existing plain fixture into a temporary directory that is removed
afterwards. The bytes under test therefore stay reviewable as the plain fixture they
came from, and no opaque binary enters the repository.

`.x3dz` keeps its existing contract. The extension check is evaluated first and
short-circuits, so a `.x3dz` file is never sniffed: plain text mislabelled `.x3dz`
and corrupt `.x3dz` both still fail exactly as they did before. What changed is only
that gzip content is now recognised under *other* names.

Because `gzipOpen()` is shared by the classic and XML parsers, the capability widens
slightly beyond `.wrl` — gzip content named `.x3d` or `.x3dv` now decompresses too.
That is intended: compression is transport, and the previous `.x3d` behaviour was an
uncontrolled `UnicodeEncodeError` escaping the operator. Corrupt gzip content now
reaches the existing failure path, printing a traceback and returning `None`, which
surfaces as the usual "Failed to open file" warning instead of silently parsing
binary as VRML.

## A note on the animation fixture

`08_animation_position_route.wrl` exists to reach `action_fcurve_ensure()`, which is
the only place the importer touches Blender's Action API. Getting there needs a
complete `ROUTE` chain, not just an interpolator: `importRoute()` only builds an
Action when it sees a `value_changed` -> `set_position` route whose two DEF names both
resolve. Dropping the `ROUTE` line, or the `DEF` on either node, makes the file import
as ordinary static geometry and the animation tests stop testing anything.

The `TimeSensor` and its `fraction_changed` route are not strictly required to build
the Action, but real files always drive an interpolator from a clock and the importer
walks that route too, so the fixture keeps it.

The numbers are load-bearing:

- `key [ 0.0, 10.0 ]` are whole frame numbers, so the test can assert exact keyframe
  co-ordinates instead of comparing against an interpolated fraction.
- `keyValue [ 1 2 3, 4 5 6 ]` gives every axis a **distinct** pair of values. A fixture
  animating all three axes identically would pass even if the importer mixed up
  `array_index`, and one animating a single axis would not catch it at all.

Blender 4.4 replaced the flat `action.fcurves` list with layered actions, and 5.0
removed the old attribute outright, so on current Blender the pre-4.4 branch raises
`AttributeError: 'Action' object has no attribute 'fcurves'`. The layered branch does
not work by itself either: `bpy.data.actions.new()` returns an action with **no**
layer, strip or slot, so indexing `action.layers[0]` raises `IndexError` until that
scaffolding is created.

`test_animation_route_preserves_key_values` deliberately checks the evaluated object
transform as well as the stored keyframes. A layered action only evaluates through the
slot its ID is bound to, and Blender auto-binds only when a slot name happens to match
the object name — which imported names do not. Without an explicit bind the object ends
up owning a full, correct set of F-Curves and still never moving, so the stored-keyframe
assertions alone would pass against animation that does nothing.

## A note on the version-predicate tests

`blender_version_higher_44` is computed once, at import time, from the running
Blender's version, so it cannot be re-tested by importing the module again, and
`bpy.app.version` is read-only. The three `test_version_predicate_*` cases instead lift
the assignment's right-hand side out of `source/__init__.py` with `ast` and evaluate
**that same expression** against version tuples this machine does not have.

This is what makes the future-major property testable: the original spelling,
`version[0] > 4 and version[1] >= 4`, is false on 4.4 itself and on every 5.x release
whose minor number is below 4, yet true on 5.4 — a bug no single-version run could
have found. `test_version_predicate_matches_running_blender` ties the lifted
expression back to the flag the add-on actually computed, so the other two cannot pass
against an expression that is no longer the one in use.

## `09_inline_url_candidates.wrl` + `09_inline_child.wrl`

A VRML97 `Inline` `url` is an **MFString**: an ordered list of places to look for one
resource, tried in turn until one loads. The parser wrapped that whole list as a single
candidate, so a `list` object reached `bpy.path.resolve_ncase()` and `os.path.exists()`
raised `TypeError: stat: path should be string, bytes, os.PathLike or integer, not
list` while the file was still being parsed. The failure is in the wrapping rather than
the length, so it did not need a multi-entry url to trigger: **no** `Inline` could be
read, and the exception aborted the whole import before any geometry was built.

The two files are a pair and only test anything together — `09_inline_child.wrl` is
what the parent inlines, and its four vertices are the assertion. Keep them side by
side: the second candidate is spelled relative, so it resolves against the parent's own
directory.

The first candidate, `09_inline_absent.wrl`, must **stay absent**. A fix that simply
took `url[0]` instead of the whole list would clear the `TypeError` and still fail to
load anything, and this fixture is what separates the two. Creating that file — or
reordering the list so the existing entry comes first — silently turns the regression
back into a plain smoke test.

`castle-model-converter --validate` accepts the pair, warning only that the deliberately
absent first candidate could not be downloaded. Castle also stops at the first candidate
that loads: given a list whose first entry exists it never reports the second, which is
the ordered first-success-wins behaviour the importer now matches.

## The generated `Inline` candidate tests

The remaining `test_inline_url_*` cases build their worlds in a temporary directory via
the `inline_world()` helper rather than committing a fixture per permutation. What is
under test is the *candidate list*, so the tests vary the `url` field directly and write
whichever children that permutation needs.

`INLINE_SQUARE` and `INLINE_TRIANGLE` differ only in vertex count (4 against 3). That is
deliberate: it lets a test say *which* candidate was loaded, not merely that something
arrived. `test_inline_url_first_valid_candidate_wins` relies on it twice over — 3
vertices proves the first candidate won, and it also rules out both being merged, which
would give 7.

`test_inline_url_resolves_relative_to_its_world` changes the process working directory
before importing. Relative urls resolve against the file that names them, and without
the `chdir` the test would still pass on a resolver that leaned on the CWD.

X3D/XML is unaffected: `x3dNode` overrides `parse()` entirely and X3D `Inline` is an
upstream `# TODO`, so an `<Inline>` element imports as an empty scene both before and
after this change. The repaired code path is classic-VRML only.

## The unresolved-`USE` fixtures (`10`–`15`)

`10` and `11` are the valid controls and must keep resolving exactly as they did:
`castle-model-converter --validate` accepts both with no warnings at all. Everything
asserted about them — two meshes, 16 vertices, and the parser's reference binding to
the DEF'd node itself — is unchanged behaviour, so these two pass on the unpatched
source as well. That is the point of a control.

**`12`, `13`, `14` and `15` are intentionally malformed and are not standards-valid
regressions.** VRML97 resolves a `USE` against a name already established in the same
namespace, and none of these files provide one. Castle rejects every one of them:

| Fixture | `castle-model-converter --validate` |
|---|---|
| `12_use_undefined_dangling.wrl` | rejected — *node name "MissingThing" undefined* |
| `13_use_undefined_multiple.wrl` | rejected — *node name "MissingOne" undefined* |
| `14_use_forward_reference.wrl` | rejected — *node name "LaterBox" undefined* |
| `15_use_undefined_sfnode_field.wrl` | rejected — *node name "NoSuchNode" undefined* |

Do not "fix" these files. A later reader who repairs the dangling names to make the
validator happy deletes the regression: what is under test is that the importer
degrades in a controlled way on input like this rather than raising a bare `KeyError`
out of the parser and abandoning the whole file. Castle does the same thing —
for `12`–`14` it warns and skips the rest of the file, and for `15` it warns and
converts the scene in full.

`15` is the one that matches the corpus. Three blaxxun avatar files in the reference
corpus carry `field SFNode welder USE Welder` inside a `Script` interface with no
`DEF Welder` anywhere in the file, and that construct — not a bare `USE` in a children
list — is what the importer used to die on. The fixture keeps a *resolvable* SFNode
field (`USE Ticker`) next to the dangling one, so a recovery that quietly aliased the
bad reference to some other node would be caught.

`14` deserves its own note. A forward `USE` must **not** be bound once the `DEF` is
later seen: reuse the file never described would be invented. One box arrives, not two.

Two of these tests reach past the geometry counts on purpose.
`test_unresolved_use_leaves_no_node_in_the_tree` walks the parsed tree and asserts no
`NODE_REFERENCE` survives, because a live reference node with `reference = None` would
be a poison node — `getRealNode()` hands back the reference node itself and every
consumer downstream then reads the wrong thing.
`test_unresolved_use_preserves_sibling_order_and_indices` compares how many token lines
the reference consumed against the same file with the `DEF` restored, so the recovery
cannot quietly shift the following sibling by a line.

Warnings are asserted through a handler attached to the add-on's own logger
(`captured_importer_warnings()`), not by scraping stdout, so nothing depends on terminal
colouring or traceback formatting.

X3D/XML already behaved this way: `x3dNode.parse()` catches an unresolvable `USE`,
logs `Reference %s not found`, and removes the node from its parent. The classic-VRML
path was simply missing the same handling, and now mirrors it.


## The GLView `EXTERNPROTO` fixtures (`16`–`22`)

These cover a **historical vendor dialect**, not a VRML97 conformance gap, and the
distinction is the whole point of the group. Read this before touching any of them.

### What the dialect is

GLView 3.20 — the build blaxxun shipped with its developer material — and GLView 4.3
wrote the `EXTERNPROTO` for an extension node *inline at its first use*, leaving the
name of the field being filled in on the front of the declaration:

```
children EXTERNPROTO BspTree [
    exposedField SFRotation plane
    exposedField SFNode front
    exposedField SFNode overlap
    exposedField SFNode back
    ]
["urn:inet:blaxxun.com:node:BspTree","http://www.blaxxun.com/vrml/protos/nodes.wrl#BspTree","nodes.wrl#BspTree"]
BspTree {
    plane 0 1 6.33266e-011 -1.057
    ...
}
```

The field prefix is a real field assignment: the node that follows the url list *is*
the value of that field. The declaration is simply emitted at the point of use instead
of being hoisted to the top of the file.

**This is not valid VRML97.** A `protoStatement` may appear in `vrmlScene` and in a
`protoBody`; it may not stand in a field value position. Both conforming placements
already worked and are kept as controls in `17` and `18`.

### Castle's verdict

`castle-model-converter` accepts the two controls with no output at all, and rejects
every one of the other four:

| Fixture | `castle-model-converter` |
|---|---|
| `17_externproto_standard_toplevel.wrl` | accepted, silently |
| `18_externproto_standard_in_proto_body.wrl` | accepted, silently |
| `19_externproto_glview_children_field.wrl` | rejected — *Invalid X3D node content … inside "Group": got identifier (unquoted in X3D file) "Marker"* |
| `20_externproto_glview_geometry_field.wrl` | rejected — *Expected node type or DEF or USE, got keyword "EXTERNPROTO"* |
| `21_externproto_extra_token_rejected.wrl` | rejected — *Expected "{", got keyword "EXTERNPROTO"* |
| `22_externproto_numeric_name_rejected.wrl` | rejected — *Expected name, got integer 3* |

Those rejections are **expected results, not defects to fix.** They are also how the
fixtures are known to be faithful: Castle gives the real `map07.bsp.wrl` the same
diagnostic it gives `19`, and the real `trimmednurbs.wrl` the same one it gives `20`.

Do not repair these files to make the validator happy. A reader who hoists the
`EXTERNPROTO` in `19` to the top of the file has deleted the regression.

### Why the layout is load-bearing

`19` and `20` keep GLView's tabs and its `[` hugging the proto name, because the defect
was in *which line the parser resumed on*. `vrmlFormat()` normalises

```
children EXTERNPROTO Marker[
```

into two lines, `children EXTERNPROTO Marker` followed by `[`. `is_nodeline()` did not
see its dedicated `EXTERNPROTO` case, because the normalised line begins with
`children`; it fell through to the generic `var [` rule, which returns the line *after*
the bracket. Meanwhile `getExternprotoName()` finds the keyword by membership rather
than by position, so `__parse()` still took the proto branch — with an index one line
too far — and died on `raise ValueError` ("Failed to parse new node"). Reflow the
bracket onto its own line in the fixture and that whole sequence stops happening.

### What is actually recognised

`is_vendor_field_externproto()` accepts a declaration line only when it splits into
**exactly three tokens**, the middle one is `EXTERNPROTO`, and the outer two are bare
identifiers; `is_nodeline()` additionally requires the interface `[` on the next line.
Recognition then does one thing: it returns the index a bare `EXTERNPROTO` would have
returned, so the interface is read from its opening bracket.

It does not widen what counts as an `EXTERNPROTO`. Every line the change affects
already reached the proto branch and already raised, so nothing that previously
imported can behave differently.

`21` and `22` are the boundary. They must keep failing exactly as they did before, and
`test_vendor_recognition_predicate_is_narrow` exercises the predicate directly over the
shapes either side of the dialect.

### Why `20` imports nothing

`20` asserts zero meshes, and that is correct. The importer does not resolve a `PROTO`
instance sitting in a `Shape`'s `geometry` field even when the file is written in
conforming VRML97 — the conforming equivalent produces no mesh either. What `20`
guards is that the file parses to completion instead of raising. The same limitation is
why the historical GLView 4.3 NURBS samples parse but produce no geometry; that is a
separate, pre-existing gap and deliberately not addressed here.

`test_glview_children_externproto_matches_the_conforming_form` is the strongest of the
group: `17` and `19` express the same construct, so it asserts they import *identically*
— object, mesh, vertex and polygon counts alike. A change that made the vendor path
skip tokens rather than read them would show up there rather than as a crash.

## The `IndexedFaceSet` normal fixtures (`23`–`24`)

`23` and `24` are the same geometry — two quads sharing an edge, six vertices, eight
corners — and differ only in `normalIndex`. Keeping them identical apart from that one
field is what makes the pair a controlled comparison: any difference the suite observes
between them is attributable to the normal data and nothing else.

### What the bad data is

Historical blaxxun avatars (`steve2.wrl` in the compatibility corpus is the worked
example) declare `normalPerVertex TRUE` and then write a `normalIndex` holding one index
per *face*, separated by `-1`:

```
normalPerVertex TRUE
normalIndex [ 0, -1, 1, -1, 2, -1, ... ]
```

That data is **non-conformant**. Under `normalPerVertex TRUE`, a non-empty
`normalIndex` is indexed analogously to `colorIndex`: it must hold enough indices to
correspond to `coordIndex`, with its `-1` end-of-face markers in the corresponding
places (ISO/IEC 14772-1:1997, `IndexedFaceSet`). A per-face list satisfies neither
requirement — it does not supply one index per mesh corner, and its `-1`s fall where
real indices are expected, so they are read as indices into the `Normal` node's vector
list, where they do not belong.

So `23` is a deliberately malformed fixture, not a valid VRML97 one: its *syntax* is
well-formed and its node structure is ordinary, but its normal data violates the
`normalIndex` cardinality and separator requirements. Permissive browsers accept it
anyway — Castle validates `23` with no warnings at all, and loads `steve2.wrl` itself,
carrying the `Normal` nodes and their `normalIndex` through a conversion verbatim. That
tolerance is why the data survived in historical content, and it is the behaviour the
importer has to be robust against; it is not evidence that the data conforms.

### Why it used to abort the file

`importMesh_IndexedFaceSet()` de-flattens `normalIndex` per face and builds one vector
per corner. Both defects above surface as importer crashes rather than as a rejected
file:

- too few (or too many) corners reaches
  `attributes["temp_custom_normals"].data.foreach_set("vector", co)`, and a
  `FLOAT_VECTOR`/`CORNER` attribute takes **exactly** three floats per loop. Any other
  length raises a bare `RuntimeError: internal error setting the array` — the message
  names neither the file nor the field.
- an out-of-range index raises `IndexError` while the list is still being built, before
  any length check could run.

Either one propagated out of the operator, so a single unusable `normalIndex` cost the
entire file. `steve2.wrl` imported nothing at all.

`test_corner_attribute_rejects_a_mismatched_array` pins that Blender invariant directly
on a scratch mesh, so the reason the guard exists stays checkable independently of any
fixture.

### What the fix does, and what `24` protects

The importer now validates the de-flattened index list — one index per corner, every
index inside the `Normal` node — *before* dereferencing it. Normals that fit are applied
exactly as before; normals that do not are dropped with a warning and the geometry is
kept, leaving Blender to compute normals itself.

`24` is the reason the guard cannot simply be widened into "skip normals when anything
looks odd". It supplies a genuine per-corner `normalIndex`, and the suite asserts it
still reaches `normals_split_custom_set()` with the `+Z` normals the fixture names. `23`
asserts the complement: `has_custom_normals` is false, no `temp_custom_normals` scratch
attribute is left behind, and the six vertex positions and both quads' connectivity are
unchanged.

Asserting positions and connectivity, not just counts, is deliberate — it is what stops
an implementation that "fixes" the crash by discarding or reordering geometry from
passing the suite.

## The VRML 1.0 fixtures (`25`–`29`)

### VRML 1.0 is not VRML97, and never was

The two share a name and nothing else that matters here: different node set
(`Separator`, `Coordinate3`), different field syntax, different file header.
This importer reads VRML97 and XML X3D. It does not read VRML 1.0 and this lane does
not change that — it only makes the refusal visible.

Handed a VRML 1.0 file, the classic parser used to tokenize it happily, look for the
VRML97 nodes `load_web3d()` dispatches on, find none of them, and return `FINISHED`
over an empty scene. That is indistinguishable from importing a file that genuinely
holds nothing, which is the whole defect: the user is told the import worked.

The format is not rare in historical content. In the compatibility corpus roughly one
`.wrl` in thirty is VRML 1.0, and most of the corpus is gzip-compressed under an
ordinary `.wrl` name.

### The recognition rule

The header is the first line of the file, and only its version token is read:

```
#VRML V1.0 ascii     VRML 1.0   -- declined
#VRML V2.0 utf8      VRML97     -- the classic parser's input
#X3D V3.0 utf8       classic X3D
```

`isVrml1Header()` matches `#VRML V1.0` at the start of the first line,
case-sensitively, followed by whitespace or nothing. A UTF-8 BOM ahead of the `#` is
tolerated; nothing else is.

Both halves of that are load-bearing, and `test_version_detection_is_narrow` pins the
negatives as tightly as the positives:

- **First line only.** `27` is VRML97 that quotes `#VRML V1.0 ascii` in a comment and
  again inside a `WorldInfo` string. A substring search would refuse a file that
  imports fine today.
- **`#VRML` specifically.** An XML X3D document opens `<?xml version="1.0"?>`, and
  classic X3D opens `#X3D`. Neither may be mistaken for VRML 1.0.

The corpus also holds near-misses — `#vrml v1.0 ascii`, `# VRML V1.0 ascii`,
`#VRML 1.0 ASC11` — that this deliberately does **not** recognize. They are not
conformant headers, and each one accepted is a file the importer stops trying to read.
They keep the previous behaviour, and so does `28`: a file with no header at all is not
evidence of a version, so headerless input is still parsed as before.

### Detection runs on decompressed text

Phase 1B made gzip detection content-based, because compressed VRML is routinely
distributed under a plain `.wrl` name. Version detection sits after it, on the
decompressed text, so a gzipped VRML 1.0 file is judged by the same rule as a plain
one — the header is not visible in the raw bytes at all.
`test_gzipped_vrml1_is_declined_too` compresses `25` at run time rather than committing
a binary fixture, the same way the Phase 1B tests do.

### What the user gets

`vrml_parse()` raises `UnsupportedFormatError`, `load()` catches it, and reports it.
A selection in which *every* file was identified as VRML 1.0 is reported as an error
and returns `{'CANCELLED'}` — nothing was imported, so the operator must not claim
success.

In a mixed selection, the files positively identified as VRML 1.0 are skipped and named
in a warning, and every other selected file keeps the importer's existing per-file
behaviour; the result is `{'FINISHED'}`.

**`FINISHED` here does not mean any file produced geometry.** What `load()` counts is
"were all the selected files recognized as VRML 1.0", not "did any file import
successfully". A VRML97 file that fails to parse still contributes nothing and is still
counted as though it had been handled, because parse failures are logged and swallowed
inside `load_web3d()` exactly as they were before this lane.
`29_vrml2_no_root_node.wrl` and
`test_mixed_selection_with_an_unparsable_sibling_still_finishes` pin that: paired with
`25`, the selection reports `FINISHED` with a warning over an empty scene.

That is a real limitation of the importer's older success accounting, and it is
recorded rather than fixed. This lane only tracks recognized VRML 1.0 skips; redesigning
`load_web3d()`'s return contract and the generic parse-failure propagation is separate
work, and doing it here would have put an unrelated behaviour change behind a
diagnostic fix.

The message names both the version refused and the versions that would work:

> VRML 1.0 is not supported. This importer reads VRML97 (VRML 2.0) and XML X3D.

"XML X3D" is deliberate rather than a bare "X3D". `load_web3d()` sends only `.x3d` and
`.x3dz` to the XML parser; `.x3dv` — classic-encoded X3D — is routed to the VRML97
parser and `__init__.py` documents it as partially supported. Naming the encoding the
importer actually reads keeps the message from promising more than it delivers. The
tests assert that substance rather than the exact wording.

## The `PixelTexture` fixtures (`30`–`31`)

### The field holds integers, not fixed-width colours

A `PixelTexture`'s `image` field is a width, a height, a plane count, and then one
`SFInt32` per pixel. Those integers are conventionally written in hexadecimal, but they
are still integers: how many digits appear depends on the *value*, not on the plane
count. A one-plane texture writes `0xFF`, a four-plane one writes `0xAABBCCDD`, and any
generator is free to drop leading zeros — black is as legitimately `0x0` as it is
`0x000000`.

The importer read them with `0x[0-9a-fA-F]{6}`, a fixed six digits, which is wrong in
both directions and fails in two quite different ways:

- **Short tokens are skipped entirely.** The pattern never matches `0x0`, so those
  pixels vanish from the decoded run and it comes out shorter than `width * height`.
  `Image.pixels` is sized from the image's own dimensions and refuses any other length,
  so the assignment raises `ValueError` and takes the whole import down — one
  abbreviated pixel costs every object in the file. `30` is that case, with a single
  `0x0` among three ordinary six-digit values.
- **Long tokens are truncated.** Against `0xFF000080` the pattern matches the first six
  digits and leaves the last two behind, so the count still looks right and nothing
  raises — the decoder just reads `0xFF0000` as a four-plane value, which shifts every
  channel along by one and invents an alpha. `31` pins that, with a different alpha per
  pixel so a test cannot pass by assuming opaque.

Matching the whole token (`0x[0-9a-fA-F]+`) reads both correctly, because the token
boundary is what actually delimits a value.

Both fixtures assert the decoded colours and alpha, not merely that the import
survived: the second failure never raised in the first place, and a test that only
counted pixels would have gone on passing through it. Comparing the whole buffer in
order also pins pixel order — VRML and Blender both index from the bottom-left row
upwards, and the decoder writes values straight through, so this lane changes no
orientation.

### A declared size the data cannot fill

Correcting the pattern is what fixes the historical file this came from — an independent
parse of it finds exactly `100 * 97` values, so nothing was ever wrong with the asset.
But a genuine disagreement between the declared size and the data is still possible in
content this old, and the importer already noticed it: it logged a warning and then
assigned the mismatched buffer anyway, which is the `ValueError` again.

The warning now acts. The declared dimensions are kept — they are what the texture
coordinates were authored against — and the buffer is reconciled to them, so a bad
texture costs the texture rather than the import.

The two directions are not symmetric, and both are pinned:

- **Fewer values than declared** — the run is padded. There is no alternative here:
  a short buffer is one Blender will not accept at any size.
  `test_pixeltexture_count_mismatch_no_longer_raises` builds the case at run time by
  relabelling `30` as a 3x2 image.
- **More values than declared** — the surplus is discarded, and the leading values
  survive unshifted. This one is a real choice rather than a forced one: an overlong run
  could equally be read as evidence that the declared width and height were wrong. It is
  not read that way, because the geometry's texture coordinates were authored against
  the declared size and quietly resizing the image would move the texture on the model.
  `test_pixeltexture_excess_values_are_truncated` builds it by appending two further
  values to `30` while leaving it declared 2x2, and asserts the surviving pixels rather
  than only the buffer length — truncation and a reordering that happened to drop two
  values are indistinguishable on counts alone.

Both cases are generated at run time from `30` rather than committed as fixtures, so
the repository holds no file that is malformed in a second, unrelated way.
