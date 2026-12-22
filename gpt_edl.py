#!/usr/bin/env python3
"""
Read / write the GPT over Kyocera EDL, reusing kyocera-edl/tool.py.

  python3 gpt_edl.py <path/to/kyocera-edl> read-all      <prefix>    # <prefix>_primary.bin + <prefix>_backup.bin, one session
  python3 gpt_edl.py <path/to/kyocera-edl> read-primary  <out.bin>   # LBA 0..33
  python3 gpt_edl.py <path/to/kyocera-edl> read-backup   <out.bin>   # last 33 LBAs (entries + header)
  python3 gpt_edl.py <path/to/kyocera-edl> write-primary <in.bin>    # LBA 0..33, then read back & compare

write-primary refuses unless <in.bin> is exactly 34*512 bytes, has "EFI PART" at LBA1,
and both its header CRC and entry-array CRC are valid.
The backup GPT is never written by this script.

Each run ends with a Sahara reset (like tool.py), which reboots the phone. Start every run from a
fresh Kyocera EDL boot (NOTPUSH on SD) with 0482:0a7f visible in lsusb, and do not run tool.py
in the same EDL session first.
"""
import signal
import struct
import sys
import time
import zlib
from pathlib import Path

SS = 512
PRIMARY_SECTORS = 34


def gpt_ok(blob: bytes) -> str:
    if len(blob) != PRIMARY_SECTORS * SS:
        return f"size {len(blob)} != {PRIMARY_SECTORS * SS}"
    h = blob[SS:2 * SS]
    if h[:8] != b"EFI PART":
        return "no EFI PART at LBA1"
    hsize, hcrc = struct.unpack_from("<II", h, 12)
    hb = bytearray(h[:hsize])
    struct.pack_into("<I", hb, 16, 0)
    if zlib.crc32(bytes(hb)) & 0xffffffff != hcrc:
        return "header CRC mismatch"
    ent_lba, n, esz, ecrc = struct.unpack_from("<QIII", h, 72)
    arr = blob[ent_lba * SS:ent_lba * SS + n * esz]
    if len(arr) != n * esz or zlib.crc32(arr) & 0xffffffff != ecrc:
        return "entry-array CRC mismatch (or entries outside LBA0..33)"
    return ""


def names(blob: bytes):
    h = blob[SS:2 * SS]
    ent_lba, n, esz = struct.unpack_from("<QII", h, 72)
    out = []
    for i in range(n):
        e = blob[ent_lba * SS + i * esz:ent_lba * SS + (i + 1) * esz]
        nm = e[56:128].decode("utf-16le", "replace").split("\0")[0]
        if nm:
            out.append(nm)
    return out


def main():
    if len(sys.argv) != 4:
        print(__doc__)
        sys.exit(2)
    tooldir, action, path = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    sys.path.insert(0, str(tooldir))
    import logging
    logging.basicConfig(level=logging.INFO, format="  %(levelname)s %(message)s")
    import tool  # kyocera-edl/tool.py

    if action == "write-primary":
        blob = path.read_bytes()
        err = gpt_ok(blob)
        if err:
            raise SystemExit(f"refusing to write {path}: {err}")
        km = [n for n in names(blob) if n.startswith("keymas")]
        print(f"image OK; keymaster-like entries: {km}")
    elif action not in ("read-primary", "read-backup", "read-all"):
        raise SystemExit(f"unknown action {action}")

    qdl = tool.Qdl(0x0482, 0x0a7f)
    print("waiting for Kyocera EDL device (0482:0a7f)...")
    tries = 0
    while not qdl.connect():
        tries += 1
        print(f"  not connected yet (try {tries}); lsusb must show 0482:0a7f", end="\r", flush=True)
        time.sleep(2)
    print()
    def _timeout(*_):
        raise TimeoutError("device stopped answering (120 s watchdog)")
    signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(120)  # tool.py's USB read loop never gives up on its own
    try:
        sah = qdl._sahara
        if action == "read-all":
            pri = sah.vendor_cmd_b9_read_raw(0, PRIMARY_SECTORS)
            if not pri:
                raise SystemExit("primary read failed")
            alt = struct.unpack_from("<Q", pri, SS + 0x20)[0]
            bak = sah.vendor_cmd_b9_read_raw(alt - 32, 33)
            if not bak:
                raise SystemExit("backup read failed")
            pp, bp = Path(f"{path}_primary.bin"), Path(f"{path}_backup.bin")
            pp.write_bytes(pri)
            bp.write_bytes(bak)
            print(f"saved {pp} ({len(pri)} bytes); check: {gpt_ok(pri) or 'OK'}")
            print("entries with 'keymas':", [n for n in names(pri) if n.startswith('keymas')])
            print(f"saved {bp} (LBA {alt - 32}..{alt}); last sector sig: {bak[-SS:][:8]!r}")
        elif action == "read-primary":
            data = sah.vendor_cmd_b9_read_raw(0, PRIMARY_SECTORS)
            if not data:
                raise SystemExit("read failed")
            path.write_bytes(data)
            print(f"saved {path} ({len(data)} bytes); check: {gpt_ok(data) or 'OK'}")
            print("entries with 'keymas':", [n for n in names(data) if n.startswith('keymas')])
        elif action == "read-backup":
            hdr = sah.vendor_cmd_b9_read_raw(1, 1)
            alt = struct.unpack_from("<Q", hdr, 0x20)[0]
            data = sah.vendor_cmd_b9_read_raw(alt - 32, 33)
            if not data:
                raise SystemExit("read failed")
            path.write_bytes(data)
            print(f"saved {path} (LBA {alt - 32}..{alt}); last sector sig: {data[-SS:][:8]!r}")
        else:
            # 1) look at what is on the device now (also tells us whether an earlier failed write landed)
            cur = sah.vendor_cmd_b9_read_raw(0, PRIMARY_SECTORS)
            if not cur:
                raise SystemExit("pre-read failed; nothing written")
            st = gpt_ok(cur)
            print(f"device primary GPT now: {st or 'OK'}; keymas*: {[n for n in names(cur) if n.startswith('keymas')] if not st else '-'}")
            if cur == blob:
                print("device already holds this image; nothing to do")
                return
            # 2) write without the 0xAB write-protect clear (the loader does not answer 0xAB for LBA 0);
            #    tool.py's read loop never times out, so guard the whole write with an alarm.
            ok = sah.vendor_cmd_ba_write_raw(0, blob)
            if not ok:
                raise SystemExit("write failed (see log above)")
            back = sah.vendor_cmd_b9_read_raw(0, PRIMARY_SECTORS)
            if back != blob:
                raise SystemExit("WRITE VERIFY FAILED: read-back differs!")
            print("primary GPT written and verified")
    finally:
        signal.alarm(0)
        qdl.disconnect()


if __name__ == "__main__":
    main()
