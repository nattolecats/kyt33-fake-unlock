#!/usr/bin/env python3
"""
Rename a GPT partition entry and fix the CRCs (primary and/or backup GPT).

Input file layouts handled (sector size 512 by default):
  * primary GPT dump : LBA0 (protective MBR) + LBA1 (header) + entry array ...
  * backup  GPT dump : entry array ... + header in the LAST sector of the file
  * whole-disk image : both are patched

usage:
  gpt_rename.py <in.img> <out.img> <old_name> <new_name> [--sector 512]

Typical (KYT33):
  gpt_rename.py gpt_main0.bin gpt_main0_mod.bin keymaster keymastex
  gpt_rename.py gpt_backup0.bin gpt_backup0_mod.bin keymaster keymastex
  # and to undo:
  gpt_rename.py gpt_main0_mod.bin gpt_main0_rev.bin keymastex keymaster

new_name must have the same length as old_name is NOT required, but it must be <= 36 UTF-16 chars.
The input file is never modified.
"""
import struct
import sys
import zlib


def find_headers(d, ss):
    hdrs = []
    for lba in range(len(d) // ss):
        if d[lba * ss:lba * ss + 8] == b"EFI PART":
            hdrs.append(lba)
    return hdrs


def patch(d, hdr_lba, ss, old, new):
    h = hdr_lba * ss
    (sig, rev, hsize, hcrc, _r, my_lba, alt_lba, first, last, guid,
     ent_lba, nent, esize, ecrc) = struct.unpack_from("<8sIIIIQQQQ16sQIII", d, h)
    # entry array position inside this file
    if my_lba == 1 and hdr_lba == 1:
        ent_off = ent_lba * ss  # primary dump (or whole disk)
    elif my_lba == hdr_lba:
        ent_off = ent_lba * ss  # whole-disk image, backup header
    else:
        # backup dump: entries directly precede the header in the file
        ent_off = h - nent * esize
        if ent_off < 0:
            raise SystemExit("cannot locate backup entry array")
    arr = bytearray(d[ent_off:ent_off + nent * esize])
    if zlib.crc32(bytes(arr)) & 0xffffffff != ecrc:
        raise SystemExit(f"header@LBA{hdr_lba}: entry-array CRC mismatch BEFORE patch (bad dump?)")

    hits = 0
    for i in range(nent):
        e = i * esize
        name = arr[e + 56:e + 128].decode("utf-16le").split("\0")[0]
        if name == old:
            enc = new.encode("utf-16le")
            if len(enc) > 72:
                raise SystemExit("new name too long")
            arr[e + 56:e + 128] = enc + b"\0" * (72 - len(enc))
            print(f"  header@LBA{hdr_lba}: entry {i} '{old}' -> '{new}'")
            hits += 1
        elif name == new:
            raise SystemExit(f"'{new}' already exists (entry {i})")
    if hits != 1:
        raise SystemExit(f"header@LBA{hdr_lba}: expected exactly 1 '{old}' entry, found {hits}")

    new_ecrc = zlib.crc32(bytes(arr)) & 0xffffffff
    d[ent_off:ent_off + len(arr)] = arr
    struct.pack_into("<I", d, h + 88, new_ecrc)
    hb = bytearray(d[h:h + hsize])
    struct.pack_into("<I", hb, 16, 0)
    new_hcrc = zlib.crc32(bytes(hb)) & 0xffffffff
    struct.pack_into("<I", d, h + 16, new_hcrc)
    print(f"  entries CRC {ecrc:08x} -> {new_ecrc:08x}, header CRC {hcrc:08x} -> {new_hcrc:08x}")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    ss = 512
    if "--sector" in sys.argv:
        ss = int(sys.argv[sys.argv.index("--sector") + 1])
        args = [a for a in args if a != str(ss)]
    if len(args) != 4:
        print(__doc__)
        sys.exit(2)
    src, dst, old, new = args
    d = bytearray(open(src, "rb").read())
    hdrs = find_headers(d, ss)
    if not hdrs:
        raise SystemExit("no 'EFI PART' header found (wrong sector size?)")
    for lba in hdrs:
        patch(d, lba, ss, old, new)
    open(dst, "wb").write(d)
    print(f"wrote {dst}")


if __name__ == "__main__":
    main()
