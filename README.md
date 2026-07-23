# tar-from-scratch

[![check](https://github.com/Wasserpuncher/tar-from-scratch/actions/workflows/check.yml/badge.svg)](https://github.com/Wasserpuncher/tar-from-scratch/actions/workflows/check.yml)

**A tar archive is just 512-byte blocks with an octal header. This builds and reads them by hand — and the proof is that real GNU `tar` extracts what it writes, byte-identical.**

No `tarfile`, no dependencies — the [POSIX USTAR](https://www.gnu.org/software/tar/manual/html_node/Standard.html) format, one block at a time. The claim ("I implemented tar") is not something you have to take on faith: the test suite writes an archive with this code, hands it to the system `tar` to extract, and compares every byte back — and the other direction too, reading what GNU `tar` itself produced.

It sits next to the other from-scratch work whose correctness an independent tool signs off on: a thing is only "implemented" if the reference implementation agrees.

## Use

Standard library only, Python 3.9+. It is a library and a small CLI:

```
python tar_scratch.py -c -f out.tar -C /some/dir file1 subdir   # create
python tar_scratch.py -t -f out.tar                             # list
python tar_scratch.py -x -f out.tar -C /dest                    # extract
```

As a library:

```python
from tar_scratch import TarWriter, read_tar

with open("out.tar", "wb") as fh:
    w = TarWriter(fh)
    w.add_file("hello.txt", b"Hello, tar!\n")
    w.add_dir("logs")
    w.close()

for m in read_tar(open("out.tar", "rb").read()):
    print(m.name, m.size, "checksum ok" if m.checksum_ok else "CHECKSUM BAD")
```

The header checksum is verified on read; extraction refuses any member whose path would escape the destination directory (`../` traversal).

## What it does *not* do (so the claim stays honest)

- **USTAR only:** regular files and directories. No symlinks, hardlinks, device nodes or FIFOs.
- **No GNU/PAX extensions:** a path must fit the USTAR `name[100]` + `prefix[155]` fields, split at a `/`. Longer paths raise `ValueError` instead of silently truncating.
- **No compression:** this is `tar`, not `tar.gz`. Pipe through `gzip` yourself if you want that.
- **Octal fields:** file size uses the classic octal header field, so a single member must be under 8 GiB. No base-256 encoding.
- Extraction restores **contents and directory structure**, not modes, mtimes or ownership.

## Tests

The pure-Python round-trip and header checks need nothing external. The interoperability tests run against the system `tar` (and are skipped if it is absent):

```
python -m unittest -v
```

## License

MIT — see [LICENSE](LICENSE). Related: [wetter.kaipfstr.de](https://wetter.kaipfstr.de), where every number names the source it came from.
