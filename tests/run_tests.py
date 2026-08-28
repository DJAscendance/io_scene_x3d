# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless importer regression tests for the Web3D X3D/VRML2 extension.

Run from the repository root with:

    blender --background --factory-startup --python tests/run_tests.py

Exit status is 0 when every test passes and 1 otherwise, so the runner can be
used directly as a CI step.

Design notes
------------
* The extension is loaded straight out of ``source/`` under a private module
  name.  Nothing is installed into the user's Blender configuration and
  ``--factory-startup`` keeps their preferences out of the run.
* ``sys.dont_write_bytecode`` is set before the extension is imported.  Blender
  ignores the ``PYTHONDONTWRITEBYTECODE`` environment variable, so without this
  the checkout collects ``__pycache__`` directories.
* Every path is derived from ``__file__``; nothing here is tied to a particular
  machine or checkout location.
* ``--self-test`` runs an extra case that is expected to fail, proving the
  runner actually detects and reports failures rather than always printing
  green.
"""

import contextlib
import gzip
import logging
import os
import shutil
import sys
import tempfile
import traceback

sys.dont_write_bytecode = True

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(TESTS_DIR)
SOURCE_DIR = os.path.join(REPO_ROOT, "source")
FIXTURES = os.path.join(TESTS_DIR, "fixtures")

# Argument parsing: Blender passes its own argv, ours follows a '--' separator
# when present.  Accept the flag either way so both invocations work.
SELF_TEST = "--self-test" in sys.argv

import bpy  # noqa: E402  (must follow dont_write_bytecode)


def load_extension():
    """Import the add-on from ``source/`` and register it."""
    import importlib.util

    name = "io_scene_x3d_under_test"
    if name in sys.modules:
        return sys.modules[name]

    spec = importlib.util.spec_from_file_location(
        name,
        os.path.join(SOURCE_DIR, "__init__.py"),
        submodule_search_locations=[SOURCE_DIR],
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    module.register()
    # The operator imports ``import_x3d`` lazily, so tests that reach into the
    # parser would otherwise depend on an earlier test having run an import.
    importlib.import_module(name + ".import_x3d")
    return module


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def import_path(path):
    """Import an arbitrary file and return a small summary of what arrived."""
    reset_scene()
    bpy.ops.import_scene.x3d(filepath=path)
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    return {
        "objects": len(bpy.data.objects),
        "meshes": len(meshes),
        "verts": sum(len(o.data.vertices) for o in meshes),
        "polys": sum(len(o.data.polygons) for o in meshes),
    }


def import_fixture(filename):
    """Import a fixture and return a small summary of what arrived."""
    return import_path(os.path.join(FIXTURES, filename))


def animated_object(fixture):
    """Import ``fixture`` and return the one object carrying an action."""
    import_fixture(fixture)
    animated = [o for o in bpy.data.objects
                if o.animation_data is not None and o.animation_data.action is not None]
    assert len(animated) == 1, (
        "expected exactly one animated object, got %r"
        % ([o.name for o in animated],))
    return animated[0]


def version_predicate_source():
    """Return the shipped ``blender_version_higher_44`` expression, compiled.

    The flag is evaluated once at import time from the running Blender's
    version, so it cannot be re-tested by importing the module again.  Lifting
    the expression out of the source lets the same code that ships be checked
    against version tuples this machine does not have.
    """
    import ast

    with open(os.path.join(SOURCE_DIR, "__init__.py"), encoding="utf-8") as handle:
        tree = ast.parse(handle.read())

    for node in tree.body:
        if (isinstance(node, ast.Assign)
                and any(getattr(t, "id", None) == "blender_version_higher_44"
                        for t in node.targets)):
            return compile(ast.Expression(node.value), "<version-predicate>", "eval")

    raise AssertionError("no top-level blender_version_higher_44 assignment found")


def evaluate_version_predicate(code, version):
    """Evaluate the shipped predicate as if Blender reported ``version``."""
    class _App(object):
        pass

    class _Bpy(object):
        pass

    app, stub = _App(), _Bpy()
    app.version = version
    stub.app = app
    return bool(eval(code, {"blender_version": version, "bpy": stub}))


@contextlib.contextmanager
def captured_importer_warnings():
    """Yield a list that collects the importer's WARNING+ messages.

    The diagnostic that matters is the message text, so this attaches a
    handler to the add-on's own logger rather than scraping stdout: nothing
    here depends on terminal colouring, traceback formatting, or on the
    logger's configured level surviving --factory-startup.
    """
    ext = load_extension()
    logger = ext.import_x3d.logger

    messages = []

    class _Collect(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.WARNING:
                messages.append(record.getMessage())

    handler = _Collect()
    previous_level = logger.level
    logger.addHandler(handler)
    # A handler only ever sees records the logger itself lets through.
    if previous_level > logging.WARNING or previous_level == logging.NOTSET:
        logger.setLevel(logging.WARNING)
    try:
        yield messages
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)


def unresolved_use_warnings(messages):
    """Return only the warnings about an unresolvable USE reference."""
    return [m for m in messages if "undefined DEF" in m]


@contextlib.contextmanager
def gzipped_fixture(filename, suffix):
    """Yield a gzip-compressed copy of a fixture, named with ``suffix``.

    Compressed inputs are produced at run time rather than committed as binary
    fixtures: the bytes stay reviewable as the plain fixture they came from,
    and the compressed copy is guaranteed to hold exactly those bytes.
    """
    tmpdir = tempfile.mkdtemp(prefix="io_scene_x3d_tests_")
    try:
        path = os.path.join(tmpdir, os.path.splitext(filename)[0] + suffix)
        with open(os.path.join(FIXTURES, filename), "rb") as src:
            payload = src.read()
        with gzip.GzipFile(path, mode="wb", mtime=0) as dst:
            dst.write(payload)
        yield path
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# Two inlinable children that differ only in how many vertices they carry, so
# a test can tell which candidate a run actually loaded rather than only that
# something arrived.
INLINE_SQUARE = """#VRML V2.0 utf8
Shape {
  geometry IndexedFaceSet {
    coord Coordinate { point [ 0 0 0, 1 0 0, 1 1 0, 0 1 0 ] }
    coordIndex [ 0, 1, 2, 3, -1 ]
  }
}
"""

INLINE_TRIANGLE = """#VRML V2.0 utf8
Shape {
  geometry IndexedFaceSet {
    coord Coordinate { point [ 0 0 0, 1 0 0, 0 1 0 ] }
    coordIndex [ 0, 1, 2, -1 ]
  }
}
"""


@contextlib.contextmanager
def inline_world(url_field, children):
    """Yield a world whose ``Inline`` url field is the literal ``url_field``.

    ``children`` maps a path relative to that world to the text written there,
    so a candidate can be placed beside the world, tucked in a subdirectory,
    or simply left out to make it dead.  Everything lives in a temporary
    directory: the candidate lists are what is under test, and committing a
    fixture per permutation would say less than the field it is built from.
    """
    tmpdir = tempfile.mkdtemp(prefix="io_scene_x3d_tests_")
    try:
        for relative, content in children.items():
            path = os.path.join(tmpdir, relative)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
        world = os.path.join(tmpdir, "world.wrl")
        with open(world, "w", encoding="utf-8") as handle:
            handle.write("#VRML V2.0 utf8\nInline {\n  url %s\n}\n" % url_field)
        yield world
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# --------------------------------------------------------------------------
# Test cases.  Each raises AssertionError (or any exception) to fail.
# --------------------------------------------------------------------------

def test_extension_registers():
    load_extension()
    assert hasattr(bpy.ops.import_scene, "x3d"), "import operator not registered"
    assert hasattr(bpy.ops.export_scene, "x3d"), "export operator not registered"


def test_single_line_string():
    """Control: ordinary one-line quoted strings still parse."""
    r = import_fixture("01_single_line_string.wrl")
    assert r["verts"] == 4, "expected 4 vertices, got %d" % r["verts"]
    assert r["polys"] == 1, "expected 1 face, got %d" % r["polys"]


def test_multiline_string_over_guard():
    """A legal quoted string spanning 8 physical lines must parse.

    This is the regression: a fixed four-line continuation ceiling rejected
    this file outright.
    """
    r = import_fixture("02_multiline_string_over_guard.wrl")
    assert r["verts"] == 4, "expected 4 vertices, got %d" % r["verts"]
    assert r["polys"] == 1, "expected 1 face, got %d" % r["polys"]


def test_multiline_string_long():
    """A legal quoted string spanning ~48 physical lines must parse.

    Deliberately far past any plausible raised ceiling, so that swapping one
    magic constant for a larger one does not make this pass.
    """
    r = import_fixture("03_multiline_string_long.wrl")
    assert r["verts"] == 4, "expected 4 vertices, got %d" % r["verts"]
    assert r["polys"] == 1, "expected 1 face, got %d" % r["polys"]


def test_unterminated_string_does_not_raise_index_error():
    """End-to-end safety check on a file whose quoted string is never closed.

    This test does NOT prove that the malformed file is rejected, because it is
    not rejected today.  ``vrmlFormat()`` discards the opening quote of a string
    that never closes, so the file never reaches the continuation loop in
    ``__parse()``; it is parsed as ordinary words and imported without any
    complaint.  The malformed string is silently accepted and discarded.

    That preprocessor behaviour is a **separate known defect** and is
    deliberately left alone by this patch.  Do not read a pass here as evidence
    that unterminated input is handled correctly.

    What this test does pin down is that such a file cannot take the importer
    down in an uncontrolled way: it must terminate rather than hang, and must
    never surface a bare ``IndexError`` from walking off the end of the line
    list.  The corrected continuation-loop EOF path is exercised directly by
    ``test_unterminated_string_at_eof_is_controlled``, which is the test that
    actually distinguishes pristine from patched behaviour.
    """
    try:
        import_fixture("04_multiline_string_unterminated.wrl")
    except Exception as exc:  # noqa: BLE001
        text = "%s: %s" % (type(exc).__name__, exc)
        assert "IndexError" not in text, (
            "unterminated string produced a raw IndexError instead of a "
            "controlled parse error: %s" % text
        )


def test_unterminated_string_at_eof_is_controlled():
    """The continuation loop must stop at input exhaustion, not walk past it.

    Exercised directly, because the preprocessor prevents a real file from
    reaching this branch (see the note above).  Before the fix this raised
    either the fixed-budget "infinite loop" error or an IndexError from
    ``lines[i]``; it must now raise a parse error that names the problem.
    """
    ext = load_extension()
    ix = ext.import_x3d

    # Mirror the shape vrml_parse() builds, but truncate the input in the
    # middle of a quoted string so the line list runs out before the quote
    # closes.
    ix.lines[:] = [
        "root_node____", "{",
        "dymmy_node", "{",
        'url "vrmlscript:',
        "continuation line 1",
        "continuation line 2",
    ]
    root = ix.vrmlNode(None, ix.NODE_NORMAL, -1)
    root.setRoot(os.path.join(FIXTURES, "04_multiline_string_unterminated.wrl"))
    try:
        root.parse(0)
    except IndexError as exc:
        raise AssertionError(
            "continuation loop walked off the end of the line list: %s" % exc)
    except Exception as exc:  # noqa: BLE001
        assert "unterminated" in str(exc).lower(), (
            "expected an 'unterminated string' parse error, got: %s" % exc)
        return
    raise AssertionError("running out of input did not raise a parse error")


def test_escaped_quotes_do_not_terminate_string():
    """Escaped quotes inside a multiline string must not end it early.

    Quote parity is what drives the continuation loop, so miscounting an
    escaped ``\\"`` closes the string in the wrong place.  The fixture carries
    an odd number of escaped quotes precisely so that such a regression flips
    the parity rather than cancelling out.

    Geometry alone is too blunt a detector here -- a mis-terminated string
    corrupts the script body while leaving the following Shape intact -- so
    the field value itself is checked.  Escapes must survive the round trip
    resolved: ``\\"`` arrives as ``"`` and ``\\\\`` as a single backslash.
    """
    r = import_fixture("06_multiline_string_escaped_quotes.wrl")
    assert r["verts"] == 4, "expected 4 vertices, got %d" % r["verts"]
    assert r["polys"] == 1, "expected 1 face, got %d" % r["polys"]

    ext = load_extension()
    ix = ext.import_x3d
    root, msg = ix.vrml_parse(
        os.path.join(FIXTURES, "06_multiline_string_escaped_quotes.wrl"))
    assert root is not None, "fixture failed to parse: %s" % msg

    scripts = []

    def collect(node):
        try:
            if node.getSpec() == "Script":
                scripts.append(node)
        except Exception:  # noqa: BLE001 - root/array nodes have no spec
            pass
        for child in getattr(node, "children", []):
            collect(child)

    collect(root)
    assert scripts, "Script node not found in parsed fixture"

    url = scripts[0].getFieldAsString("url", None, [])
    assert url is not None, (
        "Script url field was lost -- the string was terminated at an escaped "
        "quote instead of the real closing quote")
    for expected in ('var first = "quoted text";',
                     "var backslash = \\;",
                     "function initialize()"):
        assert expected in url, (
            "escaped-quote round trip lost %r; got: %r" % (expected, url[:200]))


def _mfstring_text(count):
    """One line holding `count` quoted entries, as vrml_count_quote sees it."""
    return " ".join('"entry %02d"' % k for k in range(count))


def test_quote_count_handles_many_quoted_entries():
    """vrml_count_quote must not cap how many quoted entries it will count.

    Each iteration of its loop consumes one *pair* of quotes, and the old
    fixed budget of 64 iterations therefore refused any text holding more
    than 64 entries -- fewer still when trailing characters forced one extra
    iteration.  Nothing about that limit is a property of VRML97.
    """
    ext = load_extension()
    count_quote = ext.import_x3d.vrml_count_quote

    for count in (0, 1, 63, 64, 65, 70, 200):
        expected = count * 2
        got = count_quote(_mfstring_text(count))
        assert got == expected, (
            "%d entries: expected %d quotes, got %d" % (count, expected, got))

    # Trailing text costs one extra iteration, which used to lower the ceiling.
    assert count_quote(_mfstring_text(70) + " ]") == 140


def test_quote_count_semantics_preserved():
    """Escapes, empty strings and unmatched quotes must count as before.

    Only the iteration budget changes; every counting rule stays put.
    """
    ext = load_extension()
    count_quote = ext.import_x3d.vrml_count_quote

    cases = [
        ("", 0),                              # no text
        ("no quotes here", 0),                # no quotes
        ('""', 2),                            # empty string
        ('"a" "b"', 4),                       # two ordinary entries
        (r'"has \" escaped quote"', 2),       # escaped quote is not a delimiter
        (r'"has \\ escaped backslash"', 2),   # escaped backslash likewise
        ('"unmatched', 1),                    # lone opening quote
    ]
    for text, expected in cases:
        got = count_quote(text)
        assert got == expected, (
            "%r: expected %d, got %d" % (text, expected, got))


def test_mfstring_many_entries_fixture():
    """A valid single-line MFString of 70 entries must import.

    This is the end-to-end form of the quote-counting regression.  The fixture
    keeps the whole list on one physical line and puts a quoted ``title``
    field ahead of it, which is what routes the line through the node
    classification path that calls ``vrml_count_quote()``.  With the old fixed
    budget the importer aborted on the whole file; the geometry after
    ``WorldInfo`` is what proves parsing got past the list.

    Entries are held as raw quoted tokens at this level, so they are asserted
    in that form rather than as unescaped Python strings.
    """
    r = import_fixture("07_mfstring_many_entries.wrl")
    assert r["verts"] == 4, "expected 4 vertices, got %d" % r["verts"]
    assert r["polys"] == 1, "expected 1 face, got %d" % r["polys"]

    ext = load_extension()
    root, msg = ext.import_x3d.vrml_parse(
        os.path.join(FIXTURES, "07_mfstring_many_entries.wrl"))
    assert root is not None, "fixture failed to parse: %s" % msg

    found = []

    def collect(node):
        try:
            if node.getSpec() == "WorldInfo":
                found.append(node)
        except Exception:  # noqa: BLE001 - root/array nodes have no spec
            pass
        for child in getattr(node, "children", []):
            collect(child)

    collect(root)
    assert found, "WorldInfo node not found in parsed fixture"

    info = found[0].getChildByName("info")
    assert info is not None, "info array not found"
    entries = info.fields
    assert len(entries) == 70, "expected 70 entries, got %d" % len(entries)
    assert entries[0] == '"entry 00"', "first entry lost: %r" % (entries[0],)
    assert entries[33] == '"entry 33"', "middle entry lost: %r" % (entries[33],)
    assert entries[-1] == '"ordinary value"', "last entry lost: %r" % (entries[-1],)
    assert entries[-4] == '""', "empty-string entry lost: %r" % (entries[-4],)
    assert entries[-2] == r'"value with \"escaped quote\""', (
        "escaped-quote entry lost: %r" % (entries[-2],))


def test_x3d_smoke():
    """The XML path must be unaffected by classic-syntax changes."""
    r = import_fixture("05_smoke.x3d")
    assert r["verts"] == 4, "expected 4 vertices, got %d" % r["verts"]


def test_gzip_compressed_wrl_imports():
    """A gzip stream named ``.wrl`` must import like its uncompressed source.

    Historical VRML is routinely shipped gzip-compressed under a plain
    ``.wrl`` name.  The importer used to pick its reader from the file
    extension alone, so those files were read as text: the compressed bytes
    survived ``surrogateescape`` decoding as a perfectly ordinary string, the
    parser found no nodes in it, and the operator still returned
    ``{'FINISHED'}`` with an empty scene -- a silent failure, not an error.

    Compression is transport, so the two imports must agree on every geometry
    count, not merely both be non-empty.  The plain result is asserted to
    carry real geometry first, otherwise ``0 == 0`` would satisfy the
    comparison.
    """
    plain = import_fixture("01_single_line_string.wrl")
    assert plain["verts"] == 4 and plain["polys"] == 1, (
        "control fixture did not import: %r" % (plain,))

    with gzipped_fixture("01_single_line_string.wrl", ".wrl") as path:
        assert path.lower().endswith(".wrl"), "test file lost its .wrl name"
        with open(path, "rb") as handle:
            assert handle.read(2) == b"\x1f\x8b", "test file is not gzipped"
        compressed = import_path(path)

    assert compressed == plain, (
        "compressed transport changed the scene: plain %r vs gzipped %r"
        % (plain, compressed))


def test_gzip_compressed_x3dz_imports():
    """``.x3dz`` is compressed X3D by contract and must keep working.

    ``gzipOpen()`` is shared by the classic and XML parsers, so content
    detection has to leave the one extension that already promises gzip
    exactly as it was.
    """
    plain = import_fixture("05_smoke.x3d")
    assert plain["verts"] == 4, "control fixture did not import: %r" % (plain,)

    with gzipped_fixture("05_smoke.x3d", ".x3dz") as path:
        compressed = import_path(path)

    assert compressed == plain, (
        "compressed .x3dz changed the scene: plain %r vs gzipped %r"
        % (plain, compressed))


def test_file_opener_detects_gzip_by_content():
    """``gzipOpen()`` must decide from the bytes, and survive short files.

    Sniffing a magic number means reading a fixed-size prefix that a small
    file may not be able to supply, so empty and one-byte inputs are checked
    alongside the compressed case.  They must come back as their own
    (possibly empty) text, never as a failed read.
    """
    ext = load_extension()
    ix = ext.import_x3d

    source = os.path.join(FIXTURES, "01_single_line_string.wrl")
    with open(source, "r", encoding="utf-8", errors="surrogateescape") as handle:
        expected = handle.read()

    with gzipped_fixture("01_single_line_string.wrl", ".wrl") as path:
        got = ix.gzipOpen(path)
    assert got == expected, (
        "gzip content under a .wrl name was not decompressed; got %r..."
        % (got[:40] if got else got,))

    tmpdir = tempfile.mkdtemp(prefix="io_scene_x3d_tests_")
    try:
        # A prefix read shorter than the magic number must not be mistaken for
        # a match, and must not raise.
        for label, payload in (("empty", b""),
                               ("one byte", b"#"),
                               ("two bytes", b"#V"),
                               ("lone 0x1f", b"\x1f")):
            probe = os.path.join(tmpdir, "short.wrl")
            with open(probe, "wb") as handle:
                handle.write(payload)
            got = ix.gzipOpen(probe)
            assert got == payload.decode("utf-8", "surrogateescape"), (
                "%s file was not returned as plain text: %r" % (label, got))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_version_predicate_selects_modern_action_api():
    """``blender_version_higher_44`` must mean exactly "4.4 or newer".

    The expression previously read ``version[0] > 4 and version[1] >= 4``,
    which is false on 4.4 itself and on any 5.x release whose minor number is
    below 4, so current Blender silently took the pre-4.4 branch.  Each
    representative version is checked against the shipped expression rather
    than against a restatement of it.
    """
    code = version_predicate_source()

    expected = {
        (4, 2, 0): False,
        (4, 3, 0): False,
        (4, 4, 0): True,
        (4, 5, 0): True,
        (5, 0, 0): True,
        (5, 2, 0): True,
        (6, 0, 0): True,
    }

    wrong = {v: evaluate_version_predicate(code, v)
             for v, want in expected.items()
             if evaluate_version_predicate(code, v) != want}
    assert not wrong, (
        "version predicate misclassifies %s"
        % ", ".join("%r -> %r (want %r)" % (v, got, expected[v])
                    for v, got in sorted(wrong.items())))


def test_version_predicate_is_future_major_safe():
    """No future major release may fall back to the removed legacy API.

    ``action.fcurves`` was deleted in 5.0, so a predicate that stops being
    true at some later version is not merely stale, it is broken.  Minor
    numbers below 4 are included because that is precisely where the original
    ``and`` spelling failed.
    """
    code = version_predicate_source()

    for major in range(4, 10):
        for minor in (0, 1, 3, 4, 9):
            version = (major, minor, 0)
            if version < (4, 4):
                continue
            assert evaluate_version_predicate(code, version), (
                "Blender %r would take the removed pre-4.4 action.fcurves path"
                % (version,))


def test_version_predicate_matches_running_blender():
    """The flag the add-on actually computed must agree with the source."""
    ext = load_extension()
    code = version_predicate_source()
    running = tuple(bpy.app.version)

    assert ext.blender_version_higher_44 == evaluate_version_predicate(code, running), (
        "imported flag %r disagrees with the expression for %r"
        % (ext.blender_version_higher_44, running))
    assert ext.blender_version_higher_44 == (running >= (4, 4)), (
        "Blender %r classified as %r" % (running, ext.blender_version_higher_44))


def test_animation_route_imports_curves():
    """A ROUTEd PositionInterpolator must produce real, reachable F-Curves.

    On Blender 4.4+ an action keeps its curves inside
    ``layers[0].strips[0].channelbag(slot)`` and a freshly created action has
    none of those, so the importer has to build them.  Asserting only that the
    operator returned ``{'FINISHED'}`` would pass against scaffolding that
    holds no animation at all, so the curves and their keyframes are checked.
    """
    ext = load_extension()
    obj = animated_object("08_animation_position_route.wrl")
    action = obj.animation_data.action

    if ext.blender_version_higher_44:
        assert len(action.layers) == 1, "expected one layer, got %d" % len(action.layers)
        assert len(action.slots) == 1, "expected one slot, got %d" % len(action.slots)
        strip = action.layers[0].strips[0]
        channelbag = strip.channelbag(action.slots[0])
        assert channelbag is not None, "no channelbag for the action's slot"
        fcurves = channelbag.fcurves
        assert obj.animation_data.action_slot is not None, (
            "action assigned without binding a slot: the curves exist but "
            "would never be evaluated")
    else:
        fcurves = action.fcurves

    by_index = {f.array_index: f for f in fcurves if f.data_path == "location"}
    assert set(by_index) == {0, 1, 2}, (
        "expected location curves on all three axes, got %r" % (sorted(by_index),))

    for axis, curve in sorted(by_index.items()):
        assert len(curve.keyframe_points) == 2, (
            "axis %d has %d keyframes, expected 2" % (axis, len(curve.keyframe_points)))


def test_animation_route_preserves_key_values():
    """The imported curve endpoints must match the fixture's keyValue pairs.

    Fixture ``08`` interpolates ``1 2 3`` to ``4 5 6`` over keys ``0`` and
    ``10``.  Both the stored keyframes and the evaluated object transform are
    checked: an action whose slot is never bound stores correct keyframes and
    still leaves the object motionless, which the stored-value check alone
    would not catch.
    """
    obj = animated_object("08_animation_position_route.wrl")
    action = obj.animation_data.action

    ext = load_extension()
    if ext.blender_version_higher_44:
        fcurves = action.layers[0].strips[0].channelbag(action.slots[0]).fcurves
    else:
        fcurves = action.fcurves

    expected = {0: (1.0, 4.0), 1: (2.0, 5.0), 2: (3.0, 6.0)}
    for curve in fcurves:
        if curve.data_path != "location":
            continue
        keys = sorted((k.co[0], k.co[1]) for k in curve.keyframe_points)
        assert [k[0] for k in keys] == [0.0, 10.0], (
            "axis %d keyed at %r, expected frames 0 and 10"
            % (curve.array_index, [k[0] for k in keys]))
        got = (round(keys[0][1], 4), round(keys[1][1], 4))
        assert got == expected[curve.array_index], (
            "axis %d holds %r, expected %r"
            % (curve.array_index, got, expected[curve.array_index]))

    for frame, want in ((0, (1.0, 2.0, 3.0)), (10, (4.0, 5.0, 6.0))):
        bpy.context.scene.frame_set(frame)
        got = tuple(round(v, 4) for v in obj.location)
        assert got == want, (
            "at frame %d the object sits at %r, expected %r -- the action is "
            "present but not being evaluated" % (frame, got, want))


def test_inline_url_candidate_list_imports():
    """An ``Inline`` whose url lists candidates must load the one that exists.

    A VRML97 Inline url is an MFString: an ordered list of places to look for
    one resource.  The parser wrapped that whole list as a single candidate,
    so a list object reached ``bpy.path.resolve_ncase()`` and
    ``os.path.exists()`` raised ``TypeError: stat: path should be string,
    bytes, os.PathLike or integer, not list`` while the file was still being
    parsed.  Nothing downstream ran, and because the failure was in the
    wrapping rather than the length, single-entry urls failed too: no Inline
    could be read at all.

    The fixture's first candidate deliberately does not exist, so a fix that
    blindly took the first entry would still fail here.
    """
    r = import_fixture("09_inline_url_candidates.wrl")
    assert r["verts"] == 4 and r["polys"] == 1, (
        "the inlined child did not arrive: %r" % (r,))


def test_inline_url_first_valid_candidate_wins():
    """Candidates are ordered: the first that loads is the one used.

    Both files exist here, so loading the second -- or both, which would give
    7 vertices -- would mean the list is being treated as a set of things to
    merge rather than as fallbacks for one resource.
    """
    with inline_world('[ "first.wrl" "second.wrl" ]',
                      {"first.wrl": INLINE_TRIANGLE,
                       "second.wrl": INLINE_SQUARE}) as world:
        r = import_path(world)
    assert r["verts"] == 3, (
        "expected the first candidate's 3 vertices, got %r" % (r,))


def test_inline_url_falls_back_to_later_candidate():
    """A dead first candidate must not stop the later ones being tried."""
    with inline_world('[ "absent.wrl" "second.wrl" ]',
                      {"second.wrl": INLINE_SQUARE}) as world:
        r = import_path(world)
    assert r["verts"] == 4, (
        "the surviving candidate was not reached: %r" % (r,))


def test_inline_url_all_candidates_missing_is_controlled():
    """Every candidate missing is a warning and an empty result, not a crash.

    This is the pre-existing behaviour for an unresolvable Inline and the
    reason the defect stayed hidden: the importer is expected to carry on.
    """
    with inline_world('[ "absent-one.wrl" "absent-two.wrl" ]', {}) as world:
        r = import_path(world)
    assert r["meshes"] == 0, "nothing should have been inlined: %r" % (r,)


def test_inline_single_url_is_unchanged():
    """One candidate behaves the same written bare or as a one-entry list."""
    with inline_world('"only.wrl"', {"only.wrl": INLINE_SQUARE}) as world:
        bare = import_path(world)
    with inline_world('[ "only.wrl" ]', {"only.wrl": INLINE_SQUARE}) as world:
        listed = import_path(world)

    assert bare["verts"] == 4, "bare url did not inline: %r" % (bare,)
    assert listed == bare, (
        "a one-entry list differs from the bare spelling: %r vs %r"
        % (listed, bare))


def test_inline_url_resolves_relative_to_its_world():
    """Relative candidates resolve against the world, not the process CWD.

    VRML asset urls are relative to the file that names them.  The import runs
    from an unrelated working directory so a resolver that leaned on the CWD
    would find nothing.
    """
    with inline_world('[ "parts/child.wrl" ]',
                      {"parts/child.wrl": INLINE_SQUARE}) as world:
        cwd = os.getcwd()
        os.chdir(tempfile.gettempdir())
        try:
            r = import_path(world)
        finally:
            os.chdir(cwd)
    assert r["verts"] == 4, (
        "a subdirectory candidate was not resolved against its world: %r"
        % (r,))


def test_self_test_sentinel():
    """Always fails. Only registered under --self-test."""
    raise AssertionError("intentional failure proving the runner reports failures")



# ---------------------------------------------------------------------------
# Unresolved USE references.
#
# Fixtures 12-15 are INTENTIONALLY MALFORMED and are not standards-valid
# regressions -- an independent VRML97 parser rejects every one of them (see
# tests/README.md).  They exist because a USE naming a DEF that was never
# declared used to raise a bare KeyError out of the parser and abandon the
# whole file, and historical content contains exactly that.  What is asserted
# here is controlled degradation: warn, drop the unresolvable reference, and
# keep importing.  Fixtures 10 and 11 are the valid controls that must keep
# resolving exactly as before.
# ---------------------------------------------------------------------------


def test_valid_use_reference_still_resolves():
    """A DEF reused by name imports as two objects and warns about nothing."""
    with captured_importer_warnings() as messages:
        r = import_fixture("10_use_def_valid.wrl")

    assert r["meshes"] == 2, "DEF/USE should give two meshes: %r" % (r,)
    assert r["verts"] == 16, "expected 8 vertices per box: %r" % (r,)
    assert r["polys"] == 12, "expected 6 faces per box: %r" % (r,)
    assert not unresolved_use_warnings(messages), (
        "a resolvable USE warned about being unresolved: %r" % (messages,))


def test_valid_use_reference_binds_the_named_node():
    """The reference resolves to the DEF'd node itself, not merely to a node.

    Counting geometry alone cannot tell a correct binding from a lucky one, so
    this checks the parser's reference identity directly.
    """
    ext = load_extension()
    root, msg = ext.import_x3d.vrml_parse(
        os.path.join(FIXTURES, "10_use_def_valid.wrl"))
    assert root is not None, "fixture failed to parse: %s" % msg

    references, defined = [], []

    def walk(node):
        if node.node_type == ext.import_x3d.NODE_REFERENCE:
            references.append(node)
        elif node.getDefName() == "ReusedBox":
            defined.append(node)
        for child in getattr(node, "children", []):
            walk(child)

    walk(root)
    assert len(defined) == 1, "expected one DEF ReusedBox, got %d" % len(defined)
    assert len(references) == 1, "expected one USE, got %d" % len(references)
    assert references[0].reference is defined[0], (
        "USE bound to %r rather than the DEF'd node"
        % (references[0].reference,))


def test_valid_use_of_transform_still_resolves():
    """Reuse of a non-leaf node keeps carrying its children."""
    with captured_importer_warnings() as messages:
        r = import_fixture("11_use_def_transform.wrl")

    assert r["meshes"] == 2, "expected the Transform's child twice: %r" % (r,)
    assert r["verts"] == 16, "expected 8 vertices per box: %r" % (r,)
    assert not unresolved_use_warnings(messages), (
        "a resolvable USE warned about being unresolved: %r" % (messages,))


def test_unresolved_use_does_not_raise_key_error():
    """A USE naming a DEF that does not exist must not abandon the file."""
    with captured_importer_warnings() as messages:
        r = import_fixture("12_use_undefined_dangling.wrl")

    assert r["meshes"] == 1, (
        "the Box after the dangling USE should still import: %r" % (r,))
    assert r["verts"] == 8, "expected the Box's 8 vertices: %r" % (r,)
    assert r["polys"] == 6, "expected the Box's 6 faces: %r" % (r,)


def test_unresolved_use_warns_with_the_missing_name():
    """The skipped reference is reported, and names the key that was missing."""
    with captured_importer_warnings() as messages:
        import_fixture("12_use_undefined_dangling.wrl")

    warned = unresolved_use_warnings(messages)
    assert len(warned) == 1, (
        "expected exactly one unresolved-USE warning, got %r" % (messages,))
    assert "MissingThing" in warned[0], (
        "the warning does not name the missing DEF: %r" % (warned[0],))


def test_unresolved_use_contributes_no_geometry():
    """The dropped reference must not smuggle in a stand-in node.

    A recovery that resolved the reference to some other node would still
    import cleanly, so this compares against the same file with the invalid
    USE removed outright: the results have to be identical.
    """
    dangling = import_fixture("12_use_undefined_dangling.wrl")

    tmpdir = tempfile.mkdtemp(prefix="io_scene_x3d_tests_")
    try:
        with open(os.path.join(FIXTURES, "12_use_undefined_dangling.wrl"),
                  encoding="utf-8") as handle:
            text = handle.read()
        without = os.path.join(tmpdir, "without.wrl")
        with open(without, "w", encoding="utf-8") as handle:
            handle.write(text.replace("    USE MissingThing\n", ""))
        removed = import_path(without)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    assert dangling == removed, (
        "skipping the invalid USE differs from deleting it: %r vs %r"
        % (dangling, removed))


def test_unresolved_use_leaves_no_node_in_the_tree():
    """The parser tree must hold no half-built reference node.

    ``reference = None`` on a live NODE_REFERENCE would be a poison node --
    ``getRealNode()`` hands back the reference node itself and every consumer
    downstream then reads the wrong thing.  The node is removed instead.
    """
    ext = load_extension()
    root, msg = ext.import_x3d.vrml_parse(
        os.path.join(FIXTURES, "12_use_undefined_dangling.wrl"))
    assert root is not None, "fixture failed to parse: %s" % msg

    dangling = []

    def walk(node):
        if node.node_type == ext.import_x3d.NODE_REFERENCE:
            dangling.append(node)
        for child in getattr(node, "children", []):
            walk(child)

    walk(root)
    assert not dangling, (
        "an unresolved reference node survived in the tree: %r" % (dangling,))
    assert "MissingThing" not in root.getDefDict(), (
        "the missing name was invented into the DEF namespace")


def test_unresolved_use_preserves_sibling_order_and_indices():
    """The node after a skipped USE parses where a resolved USE would leave it.

    The reference consumes its token line either way, so recovery must return
    the same ``new_i`` a successful lookup returns -- otherwise the following
    sibling is read one line off.
    """
    ext = load_extension()

    body = """#VRML V2.0 utf8
Group {
  children [
%s    USE Thing
    Shape {
      geometry Box { size 2 2 2 }
    }
  ]
}
"""
    definition = "    DEF Thing Shape { geometry Cone { } }\n"

    tmpdir = tempfile.mkdtemp(prefix="io_scene_x3d_tests_")
    try:
        spans = {}
        for label, prefix in (("resolved", definition), ("dangling", "")):
            path = os.path.join(tmpdir, label + ".wrl")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(body % prefix)

            seen = []
            original = ext.import_x3d.vrmlNode.parse

            def record(self, i, IS_PROTO_DATA=False, _original=original,
                       _seen=seen):
                new_i = _original(self, i, IS_PROTO_DATA)
                _seen.append((self.node_type, i, new_i))
                return new_i

            ext.import_x3d.vrmlNode.parse = record
            try:
                root, msg = ext.import_x3d.vrml_parse(path)
            finally:
                ext.import_x3d.vrmlNode.parse = original
            assert root is not None, "%s failed to parse: %s" % (label, msg)

            reference = [s for s in seen
                         if s[0] == ext.import_x3d.NODE_REFERENCE]
            assert len(reference) == 1, (
                "expected one reference in %s, got %r" % (label, reference))
            spans[label] = reference[0][2] - reference[0][1]
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    assert spans["dangling"] == spans["resolved"], (
        "a skipped USE consumed %d token lines but a resolved one consumed %d"
        % (spans["dangling"], spans["resolved"]))


def test_multiple_unresolved_uses_each_warn_and_recover():
    """Recovery does not accumulate state across several bad references."""
    with captured_importer_warnings() as messages:
        r = import_fixture("13_use_undefined_multiple.wrl")

    warned = unresolved_use_warnings(messages)
    assert len(warned) == 2, (
        "expected one warning per unresolved USE, got %r" % (messages,))
    assert any("MissingOne" in m for m in warned), "MissingOne not reported"
    assert any("MissingTwo" in m for m in warned), "MissingTwo not reported"
    assert r["meshes"] == 2, (
        "geometry between and after the bad references was lost: %r" % (r,))
    assert r["verts"] == 16, "expected 8 vertices per box: %r" % (r,)


def test_forward_use_reference_is_not_bound_retroactively():
    """A USE before its DEF stays unresolved; the later DEF still imports.

    VRML97 resolves a USE against names already established, so binding this
    afterwards would invent reuse the file does not describe.  One box must
    arrive, not two.
    """
    with captured_importer_warnings() as messages:
        r = import_fixture("14_use_forward_reference.wrl")

    warned = unresolved_use_warnings(messages)
    assert len(warned) == 1, (
        "expected the forward USE to be reported, got %r" % (messages,))
    assert "LaterBox" in warned[0], "the warning does not name the DEF"
    assert r["meshes"] == 1, (
        "the forward reference was bound retroactively: %r" % (r,))
    assert r["verts"] == 8, "expected only the DEF'd box: %r" % (r,)


def test_unresolved_use_in_sfnode_field_recovers():
    """The corpus mechanism: an SFNode field whose value is a dangling USE.

    This is the shape the blaxxun avatar files fail on
    (``field SFNode welder USE Welder``).  The enclosing Script must stay
    parseable and the geometry after it must still arrive.
    """
    with captured_importer_warnings() as messages:
        r = import_fixture("15_use_undefined_sfnode_field.wrl")

    warned = unresolved_use_warnings(messages)
    assert len(warned) == 1, (
        "expected one unresolved-USE warning, got %r" % (messages,))
    assert "NoSuchNode" in warned[0], "the warning does not name the DEF"
    assert r["meshes"] == 1, (
        "the Shape after the Script was lost: %r" % (r,))
    assert r["verts"] == 8, "expected the Box's 8 vertices: %r" % (r,)


def test_unresolved_sfnode_field_does_not_alias_another_node():
    """The dropped SFNode value is absent, and its valid sibling still binds.

    The Script declares two SFNode fields: one dangling, one resolvable.  If
    recovery aliased the bad reference to some other node, or damaged the good
    one, this is where it shows.
    """
    ext = load_extension()
    root, msg = ext.import_x3d.vrml_parse(
        os.path.join(FIXTURES, "15_use_undefined_sfnode_field.wrl"))
    assert root is not None, "fixture failed to parse: %s" % msg

    script = []
    references = []

    def walk(node):
        if node.getSpec() == "Script":
            script.append(node)
        if node.node_type == ext.import_x3d.NODE_REFERENCE:
            references.append(node)
        for child in getattr(node, "children", []):
            walk(child)

    walk(root)
    assert len(script) == 1, "expected one Script, got %d" % len(script)
    assert len(references) == 1, (
        "expected only the resolvable USE to survive, got %r" % (references,))
    assert references[0].reference is not None, "the survivor lost its binding"
    assert references[0].getSpec() == "TimeSensor", (
        "USE Ticker resolved to %r rather than the TimeSensor"
        % (references[0].getSpec(),))



# ---------------------------------------------------------------------------
# GLView field-prefixed EXTERNPROTO compatibility.
#
# GLView 3.20 (the build blaxxun shipped) and GLView 4.3 wrote the EXTERNPROTO
# for an extension node inline at its first use, keeping the name of the field
# it fills in on the front of the declaration::
#
#       children EXTERNPROTO BspTree [ ...interface... ] [ ...url... ]
#       BspTree { ... }
#
# That is not valid VRML97 -- a protoStatement may not stand in a field value
# position, and an independent conforming parser rejects it.  The importer
# recognises it anyway, because the form is common in surviving blaxxun-era
# content and every one of those files otherwise aborts outright.
#
# The tests below hold three separate lines: the conforming placements must not
# change, the vendor form must reach the same parser state a conforming
# declaration does, and syntax that only resembles the vendor form must stay
# rejected.
# ---------------------------------------------------------------------------


def externproto_interface_index(fixture):
    """Return the line ``is_nodeline()`` resumes on for the EXTERNPROTO in ``fixture``.

    The defect was never in the final exception; it was that ``is_nodeline()``
    handed back the line *after* the interface bracket while the proto parser
    expected the bracket itself.  This reproduces that decision directly, so a
    regression shows up as a wrong index rather than only as a crash.
    """
    ext = load_extension()
    ix = ext.import_x3d

    data = ix.gzipOpen(os.path.join(FIXTURES, fixture))
    formatted = ix.vrmlFormat(data)

    saved = ix.lines[:]
    ix.lines[:] = formatted
    try:
        for i, line in enumerate(formatted):
            if "EXTERNPROTO" in line:
                words = []
                node_type, new_i = ix.is_nodeline(i, words)
                return {
                    "words": words,
                    "node_type": node_type,
                    "new_i": new_i,
                    "resume_line": formatted[new_i] if 0 <= new_i < len(formatted) else None,
                }
    finally:
        ix.lines[:] = saved

    raise AssertionError("no EXTERNPROTO line found in %s" % fixture)


def test_standard_toplevel_externproto_still_imports():
    """The conforming top-level placement is untouched by the vendor support."""
    r = import_fixture("17_externproto_standard_toplevel.wrl")
    assert r["meshes"] == 1, "expected the proto's one Shape: %r" % (r,)
    assert r["verts"] == 5, "expected the library proto's 5 points: %r" % (r,)
    assert r["polys"] == 1, "expected the library proto's one face: %r" % (r,)


def test_standard_externproto_in_proto_body_still_imports():
    """The other conforming placement -- inside a PROTO body -- is untouched too."""
    r = import_fixture("18_externproto_standard_in_proto_body.wrl")
    assert r["meshes"] == 1, "expected the proto's one Shape: %r" % (r,)
    assert r["verts"] == 5, "expected the library proto's 5 points: %r" % (r,)


def test_standard_externproto_resumes_on_its_interface_bracket():
    """Pin the invariant the vendor form has to match: resume on the '['."""
    state = externproto_interface_index("17_externproto_standard_toplevel.wrl")
    assert state["words"] == ["EXTERNPROTO", "Marker"], (
        "unexpected split of a conforming declaration: %r" % (state,))
    assert state["resume_line"] == "[", (
        "a conforming EXTERNPROTO no longer resumes on its interface bracket: %r"
        % (state,))


def test_glview_children_externproto_does_not_raise():
    """The historical MFNode form parses instead of aborting the whole file.

    Before this was recognised the file died with a bare ValueError out of
    __parse(), taking every other node in it along.
    """
    r = import_fixture("19_externproto_glview_children_field.wrl")
    assert r["meshes"] == 1, "expected the proto's one Shape: %r" % (r,)


def test_glview_children_externproto_matches_the_conforming_form():
    """The vendor form and its conforming equivalent import identically.

    This is the real claim being made: the dialect is being *understood*, not
    merely stepped over.  17 and 19 express the same construct, so anything
    that made the vendor path skip tokens rather than read them would show up
    as a difference here.
    """
    conforming = import_fixture("17_externproto_standard_toplevel.wrl")
    vendor = import_fixture("19_externproto_glview_children_field.wrl")
    assert vendor == conforming, (
        "vendor form imported differently from the conforming form: %r != %r"
        % (vendor, conforming))


def test_glview_externproto_resumes_on_its_interface_bracket():
    """The vendor form reaches the same parser state a conforming one does."""
    state = externproto_interface_index("19_externproto_glview_children_field.wrl")
    assert state["words"] == ["children", "EXTERNPROTO", "Marker"], (
        "unexpected split of a vendor declaration: %r" % (state,))
    assert state["resume_line"] == "[", (
        "the vendor form no longer resumes on its interface bracket: %r" % (state,))


def test_glview_externproto_keeps_the_field_prefix_in_the_node_id():
    """The field name is preserved rather than discarded during recognition.

    Recognition only corrects the resume index; it must not rewrite the line,
    because the prefix is what tells anything downstream which field the
    following instance belongs to.
    """
    ext = load_extension()
    root, msg = ext.import_x3d.vrml_parse(
        os.path.join(FIXTURES, "19_externproto_glview_children_field.wrl"))
    assert root is not None, "fixture failed to parse: %s" % msg

    found = []

    def walk(node):
        if node.getExternprotoName() == "Marker":
            found.append(node)
        for child in getattr(node, "children", []):
            walk(child)

    walk(root)
    assert found, "no EXTERNPROTO node for Marker in the parsed tree"
    assert found[0].id[0] == "children", (
        "the field prefix was lost from the node id: %r" % (found[0].id,))


def test_glview_geometry_externproto_does_not_raise():
    """The SFNode form parses too, and lands where the conforming form lands.

    No mesh arrives from either, because the importer does not resolve a PROTO
    instance sitting in a Shape's ``geometry`` field even in conforming VRML97.
    That limitation is out of scope here; what is being guarded is that the
    file parses to completion rather than raising.
    """
    r = import_fixture("20_externproto_glview_geometry_field.wrl")
    assert r["meshes"] == 0, (
        "unexpected geometry -- the conforming equivalent produces none: %r" % (r,))


def test_extra_token_before_externproto_is_still_rejected():
    """An extra token between field and keyword is not the vendor dialect."""
    try:
        import_fixture("21_externproto_extra_token_rejected.wrl")
    except Exception:
        return
    raise AssertionError(
        "a four-token EXTERNPROTO line was accepted; recognition has widened "
        "beyond '<fieldId> EXTERNPROTO <protoId>'")


def test_non_identifier_proto_name_is_still_rejected():
    """The proto name has to be a bare identifier for the form to be recognised."""
    try:
        import_fixture("22_externproto_numeric_name_rejected.wrl")
    except Exception:
        return
    raise AssertionError(
        "'3Marker' was accepted as a proto name; the identifier check is not "
        "doing its job")


def test_vendor_recognition_predicate_is_narrow():
    """Exercise the predicate itself over the shapes around the dialect.

    The importer sees these lines through ``is_nodeline()``, which also
    requires the interface bracket on the next line.  Checking the predicate
    directly keeps the boundary explicit and cheap to re-read.
    """
    ext = load_extension()
    accept = ext.import_x3d.is_vendor_field_externproto

    assert accept(["children", "EXTERNPROTO", "BspTree"])
    assert accept(["geometry", "EXTERNPROTO", "TrimmedSurface"])
    assert accept(["surface", "EXTERNPROTO", "NurbsSurface"])
    assert accept(["trimmingContour", "EXTERNPROTO", "Contour2D"])

    for words in (
            ["EXTERNPROTO", "BspTree"],
            ["children", "junk", "EXTERNPROTO", "BspTree"],
            ["children", "EXTERNPROTO"],
            ["children", "EXTERNPROTO", "3BspTree"],
            ["children", "EXTERNPROTO", '"BspTree"'],
            ['"children"', "EXTERNPROTO", "BspTree"],
            ["children", "PROTO", "BspTree"],
            ["EXTERNPROTO", "BspTree", "children"],
    ):
        assert not accept(words), (
            "recognition is too wide: it accepted %r" % (words,))


def imported_mesh(fixture):
    """Import ``fixture`` and return its single mesh datablock."""
    import_fixture(fixture)
    meshes = [o.data for o in bpy.data.objects if o.type == "MESH"]
    assert len(meshes) == 1, "expected exactly one mesh, got %d" % len(meshes)
    return meshes[0]


# The two grids below are the same two quads, so every geometric assertion is
# shared; only the normalIndex differs.
NORMAL_FIXTURE_VERTS = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0),
                        (0.0, 1.0, 0.0), (1.0, 1.0, 0.0), (2.0, 1.0, 0.0)]
NORMAL_FIXTURE_POLYS = [(0, 1, 4, 3), (1, 2, 5, 4)]


def assert_two_quad_geometry(me, label):
    """Assert the shared topology of fixtures 23 and 24.

    Checking positions and connectivity, not just counts, is what stops a
    "fix" that suppresses the error by dropping or reordering geometry from
    passing.
    """
    assert len(me.vertices) == 6, "%s: expected 6 vertices, got %d" % (label, len(me.vertices))
    assert len(me.polygons) == 2, "%s: expected 2 polygons, got %d" % (label, len(me.polygons))
    assert len(me.loops) == 8, "%s: expected 8 loops, got %d" % (label, len(me.loops))
    got_co = [tuple(round(c, 6) for c in v.co) for v in me.vertices]
    assert got_co == NORMAL_FIXTURE_VERTS, (
        "%s: vertex positions changed: %r" % (label, got_co))
    got_polys = [tuple(p.vertices) for p in me.polygons]
    assert got_polys == NORMAL_FIXTURE_POLYS, (
        "%s: face connectivity changed: %r" % (label, got_polys))


def test_facewise_normalindex_does_not_raise():
    """A per-face normalIndex under normalPerVertex TRUE imports.

    This is the blaxxun avatar layout (steve2.wrl in the historical corpus).
    De-flattening it per-vertex yields neither one index per corner nor, once
    the -1 separators are read as indices, indices that exist, so the importer
    used to die with "internal error setting the array" out of the CORNER
    attribute, aborting the whole file.
    """
    me = imported_mesh("23_ifs_facewise_normalindex.wrl")
    assert_two_quad_geometry(me, "23")


def test_facewise_normalindex_discards_only_the_normals():
    """The unusable normals are dropped; nothing else about the mesh is.

    Blender falls back to computed normals, which is what an independent
    parser (Castle) effectively renders for this file too.
    """
    me = imported_mesh("23_ifs_facewise_normalindex.wrl")
    assert not me.has_custom_normals, (
        "unusable normalIndex was applied as custom split normals anyway")
    assert "temp_custom_normals" not in me.attributes, (
        "the scratch normal attribute was left on the mesh: %r"
        % ([a.name for a in me.attributes],))


def test_pervertex_normalindex_still_applies_custom_normals():
    """The conforming path is untouched by the guard.

    24 is 23 with a normalIndex that really does name one normal per corner.
    It must still reach normals_split_custom_set(), or the guard would have
    been written too wide and silently thrown away good normals.
    """
    me = imported_mesh("24_ifs_pervertex_normalindex.wrl")
    assert_two_quad_geometry(me, "24")
    assert me.has_custom_normals, (
        "a conforming per-vertex normalIndex no longer produces custom normals")
    assert "temp_custom_normals" not in me.attributes, (
        "the scratch normal attribute was left on the mesh: %r"
        % ([a.name for a in me.attributes],))
    normals = [tuple(round(c, 5) for c in n.vector) for n in me.corner_normals]
    assert normals == [(0.0, 0.0, 1.0)] * 8, (
        "custom split normals are not the +Z the fixture supplies: %r" % (normals,))


def test_corner_attribute_rejects_a_mismatched_array():
    """Pin the Blender invariant the guard exists to satisfy.

    A FLOAT_VECTOR/CORNER attribute takes exactly 3 floats per loop; both a
    short and a long sequence raise.  If a future Blender ever accepted these,
    the guard would be over-restrictive and this test says so.
    """
    me = bpy.data.meshes.new("corner_probe")
    me.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    exact = 3 * len(me.loops)
    for label, count in (("short", exact - 3), ("long", exact + 3)):
        attr = me.attributes.new("probe_" + label, 'FLOAT_VECTOR', 'CORNER')
        try:
            attr.data.foreach_set("vector", [0.0, 0.0, 1.0] * (count // 3))
        except RuntimeError:
            pass
        else:
            raise AssertionError(
                "a %s (%d float) array was accepted for %d loops"
                % (label, count, len(me.loops)))


class ReportRecorder:
    """Stand in for the operator so ``load()``'s reports can be inspected.

    ``bpy.ops`` turns an ERROR report into a RuntimeError and swallows the
    return value, so the return value and the message cannot be observed
    through the same call.  Driving ``load()`` with a recorder gets both, and
    a separate test covers what the operator itself does with them.
    """

    def __init__(self):
        self.reports = []

    def report(self, kind, message):
        self.reports.append((set(kind), message))


def load_with_recorder(path):
    """Call the add-on's ``load()`` on ``path``; return (result, recorder)."""
    ext = load_extension()
    reset_scene()
    recorder = ReportRecorder()
    result = ext.import_x3d.load(bpy.context, path, operator=recorder)
    return result, recorder


def assert_reported_unsupported(path, label):
    """Assert ``path`` is declined as an unsupported format, and say so."""
    result, recorder = load_with_recorder(path)
    assert result == {'CANCELLED'}, (
        "%s: expected CANCELLED, got %r" % (label, result))
    errors = [m for kind, m in recorder.reports if 'ERROR' in kind]
    assert len(errors) == 1, (
        "%s: expected one reported error, got %r" % (label, recorder.reports))
    # Assert the substance of the message, not its exact wording: it must name
    # the version that was refused and the one the importer does read.
    message = errors[0]
    assert 'VRML 1.0' in message and 'not supported' in message, (
        "%s: the report does not say VRML 1.0 is unsupported: %r" % (label, message))
    assert 'VRML97' in message or 'VRML 2.0' in message, (
        "%s: the report does not name a supported version: %r" % (label, message))
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    assert not meshes, "%s: a declined file still produced geometry" % label
    return message


def test_vrml1_is_declined_with_a_diagnostic():
    """A VRML 1.0 file is recognized and refused, not silently emptied.

    Before this, the classic parser read VRML 1.0 without complaining, found
    none of the VRML97 nodes it looks for, and the operator returned FINISHED
    over an empty scene -- indistinguishable from a file that really held
    nothing.
    """
    assert_reported_unsupported(
        os.path.join(FIXTURES, "25_vrml1_unsupported.wrl"), "plain VRML 1.0")


def test_vrml1_is_declined_through_the_operator():
    """The refusal reaches the user through the operator, not as a traceback.

    ``bpy.ops`` raises RuntimeError carrying a reported ERROR; that is the
    operator error channel, and what the message says is the point.  An
    unhandled UnsupportedFormatError would arrive here too, so the test also
    pins that the importer is not simply leaking its own exception.
    """
    load_extension()
    reset_scene()
    try:
        bpy.ops.import_scene.x3d(
            filepath=os.path.join(FIXTURES, "25_vrml1_unsupported.wrl"))
    except RuntimeError as ex:
        text = str(ex)
    else:
        raise AssertionError("the operator reported nothing for a VRML 1.0 file")
    # An exception left unhandled inside execute() also surfaces as a
    # RuntimeError here, but one whose text is a formatted traceback.  The
    # message has to be the reported one.
    assert 'Traceback' not in text, (
        "a raw traceback reached the caller: %r" % (text,))
    assert text.strip().startswith('Error: VRML 1.0 is not supported'), (
        "unexpected operator error: %r" % (text,))


def test_gzipped_vrml1_is_declined_too():
    """Compressed VRML 1.0 is judged on its decompressed text.

    Most historical .wrl content is gzipped under an ordinary name, so version
    detection has to run after Phase 1B's content-based decompression rather
    than on the raw bytes -- where the header is not visible at all.
    """
    with gzipped_fixture("25_vrml1_unsupported.wrl", ".wrl") as path:
        assert_reported_unsupported(path, "gzipped VRML 1.0")


def test_vrml2_control_still_imports():
    """The VRML97 twin of the VRML 1.0 fixture is unaffected."""
    summary = import_fixture("26_vrml2_control.wrl")
    assert summary["meshes"] == 1 and summary["verts"] == 4, (
        "the VRML97 control no longer imports: %r" % (summary,))


def test_vrml1_header_below_the_first_line_is_ignored():
    """Only the header line decides the version.

    A VRML97 file may quote the VRML 1.0 header in a comment or a string; a
    substring search would reject it.
    """
    summary = import_fixture("27_vrml1_header_in_body.wrl")
    assert summary["meshes"] == 1 and summary["verts"] == 4, (
        "a VRML97 file was rejected for mentioning the VRML 1.0 header: %r" % (summary,))


def test_headerless_file_behaviour_is_preserved():
    """Files with no header at all are still read, exactly as before.

    The historical corpus holds these, and this lane refuses only positively
    identified VRML 1.0 -- an absent header is not evidence of a version.
    """
    summary = import_fixture("28_headerless.wrl")
    assert summary["meshes"] == 1 and summary["verts"] == 4, (
        "a headerless file stopped importing: %r" % (summary,))


def test_version_detection_is_narrow():
    """Pin exactly which first lines count as VRML 1.0.

    The negatives matter more than the positives here: an XML X3D document
    opens with version="1.0", and classic X3D has a #X3D header, so a loose
    check would refuse files this importer reads today.
    """
    ext = load_extension()
    is_vrml1 = ext.import_x3d.isVrml1Header
    accepted = [
        "#VRML V1.0 ascii\nSeparator {}\n",
        "#VRML V1.0\n",                        # no character set
        "#VRML V1.0 ascii\r\nSeparator {}\n",  # CRLF
        "\ufeff#VRML V1.0 ascii\n",            # UTF-8 BOM
    ]
    for text in accepted:
        assert is_vrml1(text), "not recognized as VRML 1.0: %r" % (text,)
    rejected = [
        "#VRML V2.0 utf8\nShape {}\n",
        "#X3D V3.0 utf8\nShape {}\n",
        '<?xml version="1.0"?>\n<X3D profile="Immersive"></X3D>\n',
        "#VRML V2.0 utf8\n# see also #VRML V1.0 ascii\n",  # header quoted later
        "#VRML V1.00 ascii\n",                            # different version
        "Shape {}\n",                                     # no header
        "",
    ]
    for text in rejected:
        assert not is_vrml1(text), "wrongly recognized as VRML 1.0: %r" % (text,)


def test_x3d_xml_still_imports():
    """The XML path is untouched by classic-format version detection."""
    summary = import_fixture("05_smoke.x3d")
    assert summary["meshes"] == 1 and summary["verts"] == 4, (
        "X3D XML import regressed: %r" % (summary,))


class SelectedFile:
    """Stand in for a Blender file-select entry, which carries only a name."""

    def __init__(self, name):
        self.name = name


def load_selection(names):
    """Call ``load()`` on a multi-file selection of fixtures.

    The operator hands ``load()`` a ``directory`` plus a list of entries with a
    ``.name``, which is a different code path from the single ``filepath`` the
    other tests use.  Returns (result, recorder).
    """
    ext = load_extension()
    reset_scene()
    recorder = ReportRecorder()
    result = ext.import_x3d.load(
        bpy.context,
        os.path.join(FIXTURES, names[0]),
        operator=recorder,
        files=[SelectedFile(name) for name in names],
        directory=FIXTURES,
    )
    return result, recorder


def selection_summary():
    """Summarise what a selection left in the scene."""
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    return {
        "meshes": len(meshes),
        "verts": sum(len(o.data.vertices) for o in meshes),
    }


def assert_skipped_with_a_warning(names, label):
    """A mixed selection finishes, warns, and names what it skipped."""
    result, recorder = load_selection(names)
    assert result == {'FINISHED'}, (
        "%s: expected FINISHED, got %r" % (label, result))
    warnings = [m for kind, m in recorder.reports if 'WARNING' in kind]
    assert len(warnings) == 1, (
        "%s: expected one warning, got %r" % (label, recorder.reports))
    assert not [m for kind, m in recorder.reports if 'ERROR' in kind], (
        "%s: a mixed selection reported an error: %r" % (label, recorder.reports))
    assert 'VRML 1.0' in warnings[0], (
        "%s: the warning does not name the skipped format: %r" % (label, warnings[0]))
    return warnings[0]


def test_mixed_selection_imports_the_readable_file():
    """A VRML 1.0 file in a selection is skipped; a VRML97 sibling still imports.

    One unreadable file must not cost the whole selection, and the skip has to
    be visible -- silently dropping it is the defect this lane exists to fix.
    """
    for names, label in (
            (["25_vrml1_unsupported.wrl", "26_vrml2_control.wrl"], "VRML 1.0 first"),
            (["26_vrml2_control.wrl", "25_vrml1_unsupported.wrl"], "VRML97 first"),
    ):
        assert_skipped_with_a_warning(names, label)
        summary = selection_summary()
        assert summary["meshes"] == 1 and summary["verts"] == 4, (
            "%s: the readable file did not import: %r" % (label, summary))


def test_mixed_selection_with_an_unparsable_sibling_still_finishes():
    """Pin the boundary of this lane against the importer's older accounting.

    Phase 1I tracks only files it positively identified as VRML 1.0 and
    declined.  It does not track whether the *other* selected files produced
    anything, so a selection of one VRML 1.0 file and one VRML97 file that
    fails to parse still reports FINISHED with a warning and an empty scene.

    That is counterintuitive and it is pinned deliberately: the result belongs
    to the importer's pre-existing per-file parse-failure handling, which this
    lane does not redesign.  A future change to that accounting should update
    this test knowingly rather than discover it.
    """
    assert_skipped_with_a_warning(
        ["25_vrml1_unsupported.wrl", "29_vrml2_no_root_node.wrl"],
        "VRML 1.0 with an unparsable sibling")
    summary = selection_summary()
    assert summary["meshes"] == 0, (
        "the unparsable sibling produced geometry: %r" % (summary,))


def test_selection_of_only_vrml1_files_is_cancelled():
    """When nothing in the selection could be read, the operator must not claim success."""
    names = ["25_vrml1_unsupported.wrl", "25_vrml1_unsupported.wrl"]
    result, recorder = load_selection(names)
    assert result == {'CANCELLED'}, (
        "an all-VRML 1.0 selection reported %r" % (result,))
    errors = [m for kind, m in recorder.reports if 'ERROR' in kind]
    assert len(errors) == 1, (
        "expected one reported error, got %r" % (recorder.reports,))
    assert 'VRML 1.0' in errors[0] and 'not supported' in errors[0], (
        "the report does not say VRML 1.0 is unsupported: %r" % (errors[0],))
    assert not [m for kind, m in recorder.reports if 'WARNING' in kind], (
        "a wholly declined selection also warned: %r" % (recorder.reports,))
    summary = selection_summary()
    assert summary["meshes"] == 0, (
        "a wholly declined selection produced geometry: %r" % (summary,))


def base_color_image_at(path):
    """Import ``path`` and return the image feeding the material's base colour.

    Addressed through the material rather than by name: the importer also
    hands the wrapper an alpha texture, which leaves a second, unrelated image
    datablock in the file, and only the base-colour one carries the decoded
    PixelTexture.
    """
    from bpy_extras.node_shader_utils import PrincipledBSDFWrapper

    import_path(path)
    label = os.path.basename(path)
    materials = list(bpy.data.materials)
    assert len(materials) == 1, (
        "%s: expected one material, got %r" % (label, [m.name for m in materials]))
    slot = PrincipledBSDFWrapper(materials[0]).base_color_texture
    assert slot is not None and slot.image is not None, (
        "%s: no image reached the material's base colour" % label)
    return slot.image


def base_color_image(fixture):
    """Import a fixture by name and return its base-colour image."""
    return base_color_image_at(os.path.join(FIXTURES, fixture))


def assert_pixels(image, expected, label):
    """Assert an image's dimensions, buffer cardinality and every pixel."""
    assert tuple(image.size) == (2, 2), (
        "%s: image is %r, not the declared 2x2" % (label, tuple(image.size)))
    pixels = list(image.pixels)
    # Blender sizes the buffer from the image itself: always width * height * 4
    # floats, whatever the source had planes for.
    assert len(pixels) == 2 * 2 * 4, (
        "%s: pixel buffer holds %d floats, expected %d" % (label, len(pixels), 2 * 2 * 4))
    # Compared in order, so this also pins pixel order: VRML and Blender both
    # index from the bottom-left row upwards and the decoder writes values
    # straight through, so a change that flipped or reordered rows would show
    # up here rather than passing on counts alone.
    got = [tuple(round(v, 4) for v in pixels[i:i + 4]) for i in range(0, len(pixels), 4)]
    assert got == expected, (
        "%s: decoded pixels are %r, expected %r" % (label, got, expected))


def test_pixeltexture_short_hex_values_are_read():
    """A PixelTexture value with its leading zeros dropped is still a pixel.

    The field holds SFInt32s written in hex, so "0x0" and "0x000000" are the
    same black pixel.  Reading only six-digit tokens skipped the short one,
    left the decoded run one pixel short of width * height, and Blender
    refused the resulting buffer outright -- the whole import died on a
    ValueError from Image.pixels rather than losing one texture.
    """
    image = base_color_image("30_pixeltexture_short_hex.wrl")
    assert_pixels(image, [
        (1.0, 0.0, 0.0, 1.0),   # 0xFF0000
        (0.0, 1.0, 0.0, 1.0),   # 0x00FF00
        (0.0, 0.0, 1.0, 1.0),   # 0x0000FF
        (0.0, 0.0, 0.0, 1.0),   # 0x0 -- the short token, opaque black
    ], "short-form hex")


def test_pixeltexture_rgba_values_keep_all_four_bytes():
    """Four-plane values are eight digits wide, and all eight are significant.

    This one never raised: a six-digit read still found one token per pixel,
    so the count came out right while every channel was shifted along by one
    and the alpha was invented.  Wrong colours are quieter than a traceback,
    which is why the values here are asserted rather than only the count.
    """
    image = base_color_image("31_pixeltexture_rgba.wrl")
    assert_pixels(image, [
        (1.0, 0.0, 0.0, 0.502),          # 0xFF000080 -- half-transparent red
        (0.0, 1.0, 0.0, 1.0),            # 0x00FF00FF
        (0.0, 0.0, 1.0, 0.251),          # 0x0000FF40
        (0.0627, 0.1255, 0.1882, 0.0),   # 0x10203000 -- fully transparent
    ], "four-plane hex")


def test_pixeltexture_count_mismatch_no_longer_raises():
    """A declared size the data cannot fill degrades instead of killing the import.

    Blender sizes Image.pixels from the image and rejects any other length, so
    a file whose count genuinely disagrees with its width and height used to
    take the whole import down with it.  The declared dimensions are kept --
    they are what the texture coordinates were authored against -- and the
    missing tail is padded.
    """
    source = os.path.join(FIXTURES, "30_pixeltexture_short_hex.wrl")
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    # Same four values, now claiming to be a 3x2 image: six pixels of data are
    # declared and only four are present.
    text = text.replace("image 2 2 3", "image 3 2 3")
    tmpdir = tempfile.mkdtemp(prefix="io_scene_x3d_tests_")
    try:
        path = os.path.join(tmpdir, "mismatched.wrl")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        summary = import_path(path)
        assert summary["meshes"] == 1, (
            "the shape was lost with the texture: %r" % (summary,))
        images = [i for i in bpy.data.images if tuple(i.size) == (3, 2)]
        assert len(images) >= 1, (
            "no image at the declared size: %r"
            % ([(i.name, tuple(i.size)) for i in bpy.data.images],))
        pixels = list(images[0].pixels)
        assert len(pixels) == 3 * 2 * 4, (
            "pixel buffer holds %d floats, expected %d" % (len(pixels), 3 * 2 * 4))
        assert tuple(round(v, 4) for v in pixels[0:4]) == (1.0, 0.0, 0.0, 1.0), (
            "the data that was present did not survive the padding: %r" % (pixels[0:4],))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_pixeltexture_excess_values_are_truncated():
    """More pixel values than the declared size are dropped, not honoured.

    The mismatch above is the short direction -- fewer values than declared.
    This is the long one, and the two are not symmetric: padding a short run
    is the only way to reach a buffer Blender will accept, whereas a long run
    could just as well have been taken as evidence that the declared width and
    height were wrong.  It is not.  The dimensions are what the texture
    coordinates were authored against, so they win and the surplus is
    discarded; the leading values, which are the ones the declared size does
    describe, survive unshifted.
    """
    source = os.path.join(FIXTURES, "30_pixeltexture_short_hex.wrl")
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    # Still a 2x2 image -- four pixels declared -- but six values supplied.
    # The two extra ones are distinct from every pixel already present, so a
    # decoder that let them through anywhere in the buffer would be visible.
    text = text.replace("0x0000FF 0x0\n", "0x0000FF 0x0\n      0xFFFF00 0x00FFFF\n")
    assert "0xFFFF00" in text, "the fixture no longer has the line this test edits"

    tmpdir = tempfile.mkdtemp(prefix="io_scene_x3d_tests_")
    try:
        path = os.path.join(tmpdir, "overlong.wrl")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        with captured_importer_warnings() as messages:
            image = base_color_image_at(path)
        warned = [m for m in messages if "pixel count in PixelTexture" in m]
        assert len(warned) == 1, (
            "expected one pixel-count warning, got %r" % (messages,))
        assert "Pixels: 6" in warned[0], (
            "the warning does not report the supplied count: %r" % (warned[0],))
        # Declared dimensions kept, buffer sized from them, and the first four
        # values retained in order -- identical to the short-form fixture,
        # because the surplus is dropped rather than displacing anything.
        assert_pixels(image, [
            (1.0, 0.0, 0.0, 1.0),   # 0xFF0000
            (0.0, 1.0, 0.0, 1.0),   # 0x00FF00
            (0.0, 0.0, 1.0, 1.0),   # 0x0000FF
            (0.0, 0.0, 0.0, 1.0),   # 0x0
        ], "surplus values")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


TESTS = [
    test_extension_registers,
    test_single_line_string,
    test_multiline_string_over_guard,
    test_multiline_string_long,
    test_unterminated_string_does_not_raise_index_error,
    test_unterminated_string_at_eof_is_controlled,
    test_escaped_quotes_do_not_terminate_string,
    test_quote_count_handles_many_quoted_entries,
    test_quote_count_semantics_preserved,
    test_mfstring_many_entries_fixture,
    test_x3d_smoke,
    test_gzip_compressed_wrl_imports,
    test_gzip_compressed_x3dz_imports,
    test_file_opener_detects_gzip_by_content,
    test_version_predicate_selects_modern_action_api,
    test_version_predicate_is_future_major_safe,
    test_version_predicate_matches_running_blender,
    test_animation_route_imports_curves,
    test_animation_route_preserves_key_values,
    test_inline_url_candidate_list_imports,
    test_inline_url_first_valid_candidate_wins,
    test_inline_url_falls_back_to_later_candidate,
    test_inline_url_all_candidates_missing_is_controlled,
    test_inline_single_url_is_unchanged,
    test_inline_url_resolves_relative_to_its_world,
    test_valid_use_reference_still_resolves,
    test_valid_use_reference_binds_the_named_node,
    test_valid_use_of_transform_still_resolves,
    test_unresolved_use_does_not_raise_key_error,
    test_unresolved_use_warns_with_the_missing_name,
    test_unresolved_use_contributes_no_geometry,
    test_unresolved_use_leaves_no_node_in_the_tree,
    test_unresolved_use_preserves_sibling_order_and_indices,
    test_multiple_unresolved_uses_each_warn_and_recover,
    test_forward_use_reference_is_not_bound_retroactively,
    test_unresolved_use_in_sfnode_field_recovers,
    test_unresolved_sfnode_field_does_not_alias_another_node,
    test_standard_toplevel_externproto_still_imports,
    test_standard_externproto_in_proto_body_still_imports,
    test_standard_externproto_resumes_on_its_interface_bracket,
    test_glview_children_externproto_does_not_raise,
    test_glview_children_externproto_matches_the_conforming_form,
    test_glview_externproto_resumes_on_its_interface_bracket,
    test_glview_externproto_keeps_the_field_prefix_in_the_node_id,
    test_glview_geometry_externproto_does_not_raise,
    test_extra_token_before_externproto_is_still_rejected,
    test_non_identifier_proto_name_is_still_rejected,
    test_vendor_recognition_predicate_is_narrow,
    test_facewise_normalindex_does_not_raise,
    test_facewise_normalindex_discards_only_the_normals,
    test_pervertex_normalindex_still_applies_custom_normals,
    test_corner_attribute_rejects_a_mismatched_array,
    test_vrml1_is_declined_with_a_diagnostic,
    test_vrml1_is_declined_through_the_operator,
    test_gzipped_vrml1_is_declined_too,
    test_vrml2_control_still_imports,
    test_vrml1_header_below_the_first_line_is_ignored,
    test_headerless_file_behaviour_is_preserved,
    test_version_detection_is_narrow,
    test_x3d_xml_still_imports,
    test_mixed_selection_imports_the_readable_file,
    test_mixed_selection_with_an_unparsable_sibling_still_finishes,
    test_selection_of_only_vrml1_files_is_cancelled,
    test_pixeltexture_short_hex_values_are_read,
    test_pixeltexture_rgba_values_keep_all_four_bytes,
    test_pixeltexture_count_mismatch_no_longer_raises,
    test_pixeltexture_excess_values_are_truncated,
]

if SELF_TEST:
    TESTS.append(test_self_test_sentinel)


def main():
    print("=" * 68)
    print("io_scene_x3d importer regression tests")
    print("Blender %s" % bpy.app.version_string)
    print("repo: %s" % REPO_ROOT)
    print("=" * 68)

    passed, failed = 0, []
    for test in TESTS:
        name = test.__name__
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            failed.append((name, exc))
            print("FAIL  %s" % name)
            first = traceback.format_exc().strip().splitlines()[-1]
            print("      %s" % first[:160])
        else:
            passed += 1
            print("ok    %s" % name)

    print("-" * 68)
    print("%d passed, %d failed" % (passed, len(failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
