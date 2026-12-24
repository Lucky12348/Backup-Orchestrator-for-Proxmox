#!/usr/bin/env python3
"""Plays `vma verify -` where Proxmox's own program cannot be installed.

Same contract, read in the sources of pve-qemu (vma.c, vma-reader.c): it reads its
standard input, writes nothing, and aborts with these messages. It knows only the
start of the archive (magic number) and its length; it does not replace the real one."""

import os
import sys
from pathlib import Path

MAGIC = b"VMA\0"


def main() -> None:
    if sys.argv[1:] != ["verify", "-"]:
        print("usage: vma command [command options]")
        sys.exit(1)
    data = sys.stdin.buffer.read()
    if data[:4] != MAGIC:
        print("** ERROR: verify failed - not a vma file - wrong magic number", file=sys.stderr)
        sys.stderr.flush()
        os.abort()
    if int.from_bytes(data[4:12], "big") != len(data):
        print("** ERROR: verify failed - wrong vma extent header size", file=sys.stderr)
        sys.stderr.flush()
        os.abort()


def archive(content: bytes) -> bytes:
    return MAGIC + (len(content) + 12).to_bytes(8, "big") + content


def install(folder: Path) -> None:
    program = folder / "vma"
    program.write_text(f"#!/bin/sh\nexec {sys.executable} {__file__} \"$@\"\n", encoding="utf-8")
    program.chmod(0o755)


if __name__ == "__main__":
    main()
