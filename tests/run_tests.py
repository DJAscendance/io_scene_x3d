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


def test_self_test_sentinel():
    """Always fails. Only registered under --self-test."""
    raise AssertionError("intentional failure proving the runner reports failures")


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
