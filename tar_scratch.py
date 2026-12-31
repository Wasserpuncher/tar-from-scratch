#!/usr/bin/env python3
"""tar-from-scratch — write and read USTAR (POSIX tar) archives by hand.

No `tarfile`, no dependencies: just the 512-byte block format from the POSIX
spec, built and parsed byte for byte. The claim is not "trust me" — it is that
real GNU `tar` extracts what this writes, byte-identical, and that this reads
back what real GNU `tar` produced. The tests prove both directions against the
system `tar`.

USTAR header layout (one 512-byte block per member):
  name[100] mode[8] uid[8] gid[8] size[12] mtime[12] chksum[8] type[1]
  linkname[100] magic[6]="ustar\\0" version[2]="00" uname[32] gname[32]
  devmajor[8] devminor[8] prefix[155] pad → 512
Numeric fields are octal ASCII. The checksum is the sum of all header bytes
with the checksum field itself taken as eight spaces.
"""
from __future__ import annotations

from dataclasses import dataclass

BLOCK = 512
_MAGIC = b"ustar\x00"
_VERSION = b"00"


def _octal(value: int, width: int) -> bytes:
    """Octal ASCII in a field of *width* bytes: (width-1) digits then a NUL."""
    if not 0 <= value < 8 ** (width - 1):
        raise ValueError(f"number does not fit in a {width}-byte USTAR field")
    return ("%0*o" % (width - 1, value)).encode("ascii") + b"\x00"


def _split_name(arcname: str) -> tuple[str, str]:
    """Split a path into (name, prefix) for the USTAR name/prefix fields.

    Returns the longest prefix (<=155) split at a '/', leaving name <=100.
    Raises ValueError if the path cannot be represented in plain USTAR.
    """
    data = arcname.encode("utf-8")
    if len(data) <= 100:
        return arcname, ""
    best: tuple[str, str] | None = None
    for i, ch in enumerate(data):
        if ch == 0x2F:  # '/'
            prefix, rest = data[:i], data[i + 1:]
            if len(rest) <= 100 and len(prefix) <= 155:
                best = (rest.decode("utf-8"), prefix.decode("utf-8"))
    if best is None:
        raise ValueError(f"path too long for USTAR (needs GNU/PAX extension): {arcname!r}")
    return best


def build_header(name: str, size: int, *, mode: int = 0o644, mtime: int = 0,
                 uid: int = 0, gid: int = 0, typeflag: bytes = b"0",
                 uname: str = "", gname: str = "", prefix: str = "") -> bytes:
    """Return one 512-byte USTAR header block, checksum filled in."""
    h = bytearray(BLOCK)

    def put(off: int, text: str, length: int) -> None:
        b = text.encode("utf-8")[:length]
        h[off:off + len(b)] = b

    put(0, name, 100)
    h[100:108] = _octal(mode & 0o7777, 8)
    h[108:116] = _octal(uid, 8)
    h[116:124] = _octal(gid, 8)
    h[124:136] = _octal(size, 12)
    h[136:148] = _octal(int(mtime), 12)
    h[148:156] = b"        "        # 8 spaces while summing
    h[156:157] = typeflag
    h[257:263] = _MAGIC
    h[263:265] = _VERSION
    put(265, uname, 32)
    put(297, gname, 32)
    h[329:337] = _octal(0, 8)       # devmajor
    h[337:345] = _octal(0, 8)       # devminor
    put(345, prefix, 155)

    chksum = sum(h)
    h[148:156] = ("%06o" % chksum).encode("ascii") + b"\x00 "
    return bytes(h)


class TarWriter:
    """Write USTAR archives to a binary file object."""

    def __init__(self, fileobj):
        self.f = fileobj

    def add_file(self, arcname: str, data: bytes, *, mode: int = 0o644,
                 mtime: int = 0, uid: int = 0, gid: int = 0,
                 uname: str = "", gname: str = "") -> None:
        arcname = arcname.lstrip("/")
        if isinstance(data, str):
            data = data.encode("utf-8")
        name, prefix = _split_name(arcname)
        self.f.write(build_header(name, len(data), mode=mode, mtime=mtime,
                                  uid=uid, gid=gid, typeflag=b"0",
                                  uname=uname, gname=gname, prefix=prefix))
        if data:
            self.f.write(data)
            pad = (-len(data)) % BLOCK
            if pad:
                self.f.write(b"\x00" * pad)

    def add_dir(self, arcname: str, *, mode: int = 0o755, mtime: int = 0) -> None:
        arcname = arcname.lstrip("/")
        if not arcname.endswith("/"):
            arcname += "/"
        name, prefix = _split_name(arcname)
        self.f.write(build_header(name, 0, mode=mode, mtime=mtime,
                                  typeflag=b"5", prefix=prefix))

    def close(self) -> None:
        # A tar archive ends with two zero-filled blocks.
        self.f.write(b"\x00" * (BLOCK * 2))


@dataclass
class Member:
    name: str
    size: int
    data: bytes
    typeflag: str
    checksum_ok: bool


def _field_int(raw: bytes) -> int:
    s = raw.split(b"\x00")[0].strip()
    return int(s, 8) if s else 0


def read_tar(blob: bytes) -> list[Member]:
    """Parse an archive into its members. Verifies each header checksum."""
    members: list[Member] = []
    off = 0
    while off + BLOCK <= len(blob):
        h = blob[off:off + BLOCK]
        if h == b"\x00" * BLOCK:
            break  # end-of-archive marker
        stored = _field_int(h[148:156])
        calc = sum(h) - sum(h[148:156]) + 8 * 0x20
        name = h[0:100].split(b"\x00")[0].decode("utf-8")
        prefix = h[345:500].split(b"\x00")[0].decode("utf-8")
        full = f"{prefix}/{name}" if prefix else name
        size = _field_int(h[124:136])
        typeflag = h[156:157].decode("latin-1")
        off += BLOCK
        data = blob[off:off + size]
        off += (size + BLOCK - 1) // BLOCK * BLOCK
        members.append(Member(full, size, data, typeflag, calc == stored))
    return members


# --------------------------------------------------------------------------
# A small command-line tool, so the repo is not just a library.
# --------------------------------------------------------------------------
def _add_path(writer: "TarWriter", path: str, arcname: str) -> None:
    import os
    if os.path.isdir(path):
        writer.add_dir(arcname, mode=os.stat(path).st_mode & 0o7777,
                       mtime=int(os.stat(path).st_mtime))
        for entry in sorted(os.listdir(path)):
            _add_path(writer, os.path.join(path, entry), f"{arcname}/{entry}")
    else:
        with open(path, "rb") as fh:
            data = fh.read()
        st = os.stat(path)
        writer.add_file(arcname, data, mode=st.st_mode & 0o7777, mtime=int(st.st_mtime))


def _safe_join(dest: str, name: str) -> str:
    """Join dest+name but refuse to escape dest (path-traversal guard)."""
    import os
    target = os.path.normpath(os.path.join(dest, name))
    if os.path.relpath(target, dest).startswith(".."):
        raise ValueError(f"refusing to extract outside destination: {name!r}")
    return target


def main(argv: list[str] | None = None) -> int:
    import argparse
    import os
    import sys

    ap = argparse.ArgumentParser(description="Create, list or extract USTAR archives, from scratch.")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("-c", "--create", action="store_true", help="create archive from files")
    g.add_argument("-t", "--list", action="store_true", help="list members")
    g.add_argument("-x", "--extract", action="store_true", help="extract archive")
    ap.add_argument("-f", "--file", required=True, help="archive path")
    ap.add_argument("-C", "--directory", default=".", help="base dir for create/extract")
    ap.add_argument("paths", nargs="*", help="files/dirs to add (with -c)")
    args = ap.parse_args(argv)

    if args.create:
        with open(args.file, "wb") as fh:
            w = TarWriter(fh)
            for p in args.paths:
                full = os.path.join(args.directory, p)
                _add_path(w, full, p.strip("/"))
            w.close()
        return 0

    with open(args.file, "rb") as fh:
        members = read_tar(fh.read())

    if args.list:
        for m in members:
            print(m.name)
        return 0

    # extract
    for m in members:
        target = _safe_join(args.directory, m.name)
        if m.typeflag == "5" or m.name.endswith("/"):
            os.makedirs(target, exist_ok=True)
        else:
            os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
            with open(target, "wb") as out:
                out.write(m.data)
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
