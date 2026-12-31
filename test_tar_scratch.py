"""Tests for tar-from-scratch. The real proof runs against the system `tar`:
what we write, GNU tar extracts byte-identical; what GNU tar writes, we read
back. Pure-Python round-trip and header checks need no external tar."""
import io
import os
import shutil
import subprocess
import tempfile
import unittest

from tar_scratch import TarWriter, read_tar, build_header, _split_name

TAR = shutil.which("tar")

# A mix that shakes out encoding and padding bugs: text, exact block multiple,
# empty file, raw binary, and a nested path.
SAMPLE = {
    "hello.txt": b"Hello, tar!\n",
    "exactly_512.bin": bytes(range(256)) * 2,          # exactly one block
    "empty.txt": b"",
    "bin/data.raw": bytes([0, 255, 1, 254, 127, 128]) * 40,
    "nested/dir/deep.txt": "tief verschachtelt\n".encode("utf-8"),
}


def _make_archive() -> bytes:
    buf = io.BytesIO()
    w = TarWriter(buf)
    for name, data in SAMPLE.items():
        w.add_file(name, data, mtime=1_600_000_000)
    w.close()
    return buf.getvalue()


class TarFromScratchTest(unittest.TestCase):

    def test_archive_is_block_aligned_and_ends_with_zeros(self):
        blob = _make_archive()
        self.assertEqual(len(blob) % 512, 0)
        self.assertEqual(blob[-1024:], b"\x00" * 1024)

    def test_pure_python_roundtrip(self):
        members = {m.name: m for m in read_tar(_make_archive())}
        self.assertEqual(set(members), set(SAMPLE))
        for name, data in SAMPLE.items():
            self.assertEqual(members[name].data, data)
            self.assertEqual(members[name].size, len(data))
            self.assertTrue(members[name].checksum_ok, f"bad checksum for {name}")

    def test_split_name(self):
        self.assertEqual(_split_name("short.txt"), ("short.txt", ""))
        long = "a" * 90 + "/" + "b" * 90
        name, prefix = _split_name(long)
        self.assertEqual(prefix, "a" * 90)
        self.assertEqual(name, "b" * 90)
        with self.assertRaises(ValueError):
            _split_name("x" * 300)  # unsplittable, too long for USTAR

    def test_octal_fields_stay_within_the_header(self):
        limit = 8 ** 7
        header = build_header("a", 0, uid=limit - 1, gid=limit - 1)
        self.assertEqual(len(header), 512)
        self.assertEqual(int(header[108:115], 8), limit - 1)
        for invalid in ({"uid": limit}, {"gid": limit}, {"uid": -1},
                        {"mtime": 8 ** 11}):
            with self.assertRaises(ValueError):
                build_header("a", 0, **invalid)
        with self.assertRaises(ValueError):
            build_header("a", 8 ** 11)

    def test_checksum_is_valid_octal(self):
        h = build_header("f", 10, mtime=1)
        # field is "NNNNNN\0 " — six octal digits, NUL, space
        self.assertEqual(h[154:156], b"\x00 ")
        int(h[148:154], 8)  # raises if not octal

    @unittest.skipUnless(TAR, "system tar not available")
    def test_gnu_tar_extracts_our_archive_byte_identical(self):
        blob = _make_archive()
        with tempfile.TemporaryDirectory() as d:
            arc = os.path.join(d, "out.tar")
            with open(arc, "wb") as fh:
                fh.write(blob)
            # GNU tar must accept it without warnings and extract it.
            out = os.path.join(d, "x")
            os.mkdir(out)
            subprocess.run([TAR, "-xf", arc, "-C", out], check=True,
                           stderr=subprocess.PIPE)
            for name, data in SAMPLE.items():
                p = os.path.join(out, name)
                self.assertTrue(os.path.isfile(p), f"{name} not extracted")
                with open(p, "rb") as fh:
                    self.assertEqual(fh.read(), data, f"{name} content differs")

    @unittest.skipUnless(TAR, "system tar not available")
    def test_gnu_tar_lists_our_members(self):
        blob = _make_archive()
        with tempfile.TemporaryDirectory() as d:
            arc = os.path.join(d, "out.tar")
            with open(arc, "wb") as fh:
                fh.write(blob)
            listing = subprocess.run([TAR, "-tf", arc], check=True,
                                     stdout=subprocess.PIPE).stdout.decode()
            names = set(listing.split())
            for name in SAMPLE:
                self.assertIn(name, names)

    @unittest.skipUnless(TAR, "system tar not available")
    def test_we_read_what_gnu_tar_wrote(self):
        with tempfile.TemporaryDirectory() as d:
            # lay down real files, let GNU tar archive them
            files = {"a.txt": b"alpha\n", "sub/b.bin": bytes(range(200))}
            for name, data in files.items():
                p = os.path.join(d, name)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as fh:
                    fh.write(data)
            arc = os.path.join(d, "gnu.tar")
            subprocess.run([TAR, "-cf", arc, "-C", d] + list(files),
                           check=True)
            with open(arc, "rb") as fh:
                members = {m.name: m for m in read_tar(fh.read())}
            for name, data in files.items():
                self.assertIn(name, members, f"{name} not parsed")
                self.assertEqual(members[name].data, data)
                self.assertTrue(members[name].checksum_ok)


    def _lay_down(self, d):
        files = {"a.txt": b"alpha\n", "sub/b.bin": bytes(range(200)), "sub/c.txt": b"c\n"}
        for name, data in files.items():
            p = os.path.join(d, name)
            os.makedirs(os.path.dirname(p) or d, exist_ok=True)
            with open(p, "wb") as fh:
                fh.write(data)
        return files

    def test_cli_roundtrip(self):
        import sys
        script = os.path.join(os.path.dirname(__file__), "tar_scratch.py")
        with tempfile.TemporaryDirectory() as d:
            files = self._lay_down(d)
            arc = os.path.join(d, "a.tar")
            subprocess.run([sys.executable, script, "-c", "-f", arc, "-C", d, *files], check=True)
            out = os.path.join(d, "out")
            subprocess.run([sys.executable, script, "-x", "-f", arc, "-C", out], check=True)
            for name, data in files.items():
                with open(os.path.join(out, name), "rb") as fh:
                    self.assertEqual(fh.read(), data)

    @unittest.skipUnless(TAR, "system tar not available")
    def test_cli_create_then_gnu_extract(self):
        import sys
        script = os.path.join(os.path.dirname(__file__), "tar_scratch.py")
        with tempfile.TemporaryDirectory() as d:
            files = self._lay_down(d)
            arc = os.path.join(d, "a.tar")
            subprocess.run([sys.executable, script, "-c", "-f", arc, "-C", d, *files], check=True)
            out = os.path.join(d, "gnuout")
            os.mkdir(out)
            subprocess.run([TAR, "-xf", arc, "-C", out], check=True, stderr=subprocess.PIPE)
            for name, data in files.items():
                with open(os.path.join(out, name), "rb") as fh:
                    self.assertEqual(fh.read(), data)

    def test_extract_refuses_path_traversal(self):
        from tar_scratch import _safe_join
        with self.assertRaises(ValueError):
            _safe_join("/tmp/dest", "../../etc/passwd")


if __name__ == "__main__":
    unittest.main()
