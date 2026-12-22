## KYT33 fake unlock

A "fake" bootloader unlock for the Qua tab QZ10 (KYT33).

It is called "fake" because the real lock state (stored in RPMB) is never changed.
The bootloader is only made to read a different lock flag, which you control.
Everything can be undone by writing the original partition table back.

> [!WARNING]
> This has been tested on a single KYT33 only. You do this at your own risk.
> The included GPT images come from that one unit. If your unit has a different
> partition layout or eMMC size, writing them can make the device unbootable.
> Always dump and keep your own GPT and `devinfo` first (see "Before you start").

### Files

| File | What it is |
|---|---|
| `gpt_edl.py` | Reads/writes the primary GPT over Kyocera EDL (uses `../tool.py`) |
| `gpt_no_keymaster.bin` | Primary GPT (LBA 0-33) with `keymaster` renamed to `keymastex` |
| `gpt_stock.bin` | Primary GPT (LBA 0-33), unmodified |
| `devinfo_unlocked.img` | `devinfo` with `is_unlocked` and `is_unlock_critical` set to 1 |
| `devinfo_stock.img` | `devinfo` with all flags 0 |

### Requirements

- The [kyocera-edl](https://github.com/coara-chocomaru/kyocera-edl) tool. This folder must be inside the `kyocera-edl` folder.
- A microSD card (FAT32) with `NOTPUSH` on it, to boot into Kyocera EDL mode (`0482:0a7f`).
- **One command per EDL session.** When a command finishes, the tool resets the device
  and it does not come back on USB by itself. Before every command: hold the power key
  to turn the device off, boot it into EDL again, and check that `lsusb` shows `0482:0a7f`.
  Do not run `tool.py info` first: that also uses up the session.

### Before you start: back up

Each line below is a separate EDL session.

```
python3 gpt_edl.py .. read-all my_gpt                          # -> my_gpt_primary.bin
python3 ../tool.py dump -p devinfo -o my_devinfo.img
```

`read-all` must print `check: OK` and `['keymaster', 'keymasterbak']`.
Keep `my_gpt_primary.bin` safe. You need it to go back to stock.

To make the modified GPT from your own dump instead of using the included one:

```
python3 gpt_rename.py my_gpt_primary.bin my_gpt_no_keymaster.bin keymaster keymastex
```

### How to do fake unlock

1. Write the unlocked `devinfo`.
   ```
   python3 ../tool.py flash -p devinfo -i devinfo_unlocked.img
   ```
2. Write the modified GPT.
   ```
   python3 gpt_edl.py .. write-primary gpt_no_keymaster.bin
   ```
   It checks the file, shows the GPT that is on the device now, writes, and reads it back.
   It must end with `primary GPT written and verified`.
3. Flash LineageOS or whatever you want, and enjoy.

> [!NOTE]
> Use `gpt_edl.py` to write the GPT, not `tool.py flash --full`.
> `tool.py` first sends a write-protect clear command for LBA 0, and KYT33 never answers it,
> so `tool.py` waits forever. `gpt_edl.py` skips that command.

### Limitations

- **The QCOM Keymaster does not work with this method.** Use the software keymaster instead.
  With the stock (or a stock-based) ROM, add `ro.hardware.keystore=default` to
  `default.prop` in the boot image ramdisk.
  Gatekeeper falls back to software by itself.
- Other TrustZone apps do not work either: Widevine L1 (falls back to L3), TV, etc.
- Userdata that was encrypted on stock cannot be decrypted, because its key needs the
  Keymaster. Format data.
- The bootloader does not tell Android that it is unlocked (no `androidboot.verifiedbootstate`).
  So with the stock boot image, dm-verity treats the device as locked and a modified
  `system` will not mount. Do one of these in your boot image (the bootloader does not
  check the boot image any more, so you can change it):
  - add `androidboot.verifiedbootstate=orange` to the kernel command line, or
  - remove `verify` from the `system` entry of the fstab in the device tree.

### How to return to stock

Write the stock images first and the GPT last. Each line is a separate EDL session.

1. Write `boot`, `recovery` and `system` from your backup.
   ```
   python3 ../tool.py flash -p boot -i <your boot backup>
   ```
   Do the same for `recovery` and `system`.
2. Write the stock `devinfo` (use your own `my_devinfo.img` if you have it).
   ```
   python3 ../tool.py flash -p devinfo -i devinfo_stock.img
   ```
   The stock bootloader does not read this partition (it uses RPMB), so this step only
   cleans up.
3. Write the stock GPT (use your own `my_gpt_primary.bin` if you have it).
   ```
   python3 gpt_edl.py .. write-primary gpt_stock.bin
   ```
   Check that the device now shows `['keymaster', 'keymasterbak']`. You can see this
   with `read-all` in the next EDL session.
4. Format data.

   The recovery menu cannot be opened on the KYT33 stock recovery.
   Instead, write to the `misc` partition to force the stock recovery to wipe data:

   ```
   python3 ../tool.py flash -p misc -i misc_wipe_data.img
   ```

   Then remove the SD card and power on the device.

> [!NOTE]
> Do not format data from a custom ROM's recovery. Custom ROM encryption is not
> compatible with stock Android 8.1.

### How it works

- `aboot` decides the Verified Boot version from the partition table only.
  If a partition named `keymaster` exists it uses VB 2.0, if not it uses VB 1.0.
  It does not look at what is inside the partition.
- With VB 2.0 (on a secure-boot device), the lock state comes from RPMB, through the
  Keymaster trusted app. It cannot be changed from outside TrustZone.
- With VB 1.0, `aboot` reads the lock state from the `devinfo` partition on eMMC.
  The flags are 32-bit ints: `is_unlocked` is at `0x10`, `is_unlock_critical` is at `0x18`.
  If `is_unlocked` is 1, `aboot` skips the signature check of boot/recovery images.
- With VB 1.0, `aboot` does not use TrustZone at all. It does not load the common library
  (`cmnlib`) or the Keymaster app, and it does not send the Keymaster "milestone".
  TrustZone also refuses to load `cmnlib` from Android, so no trusted app can be loaded
  after boot. This is why the QCOM Keymaster does not work.
- Renaming the partition entry is a 1-character change plus two CRC updates.
  Writing the stock GPT back brings VB 2.0 and the real lock state back.
