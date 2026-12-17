#!/usr/bin/env nix
#! nix shell --impure --expr ``let pkgs = (builtins.getFlake "nixpkgs").legacyPackages.${builtins.currentSystem}; in pkgs.python3`` --command python3
"""Decode Rocky Talkie 5W GMRS EEPROM dumps (and diff two dumps to map settings bits)."""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

# Standard 38 GMRS/FRS CTCSS privacy codes (1..38) in 0.1 Hz units
GMRS_CTCSS_TENTHS: list[int] = [
    670, 719, 744, 770, 797, 825, 854, 885, 915, 948,
    974, 1000, 1035, 1072, 1109, 1148, 1188, 1230, 1273, 1318,
    1365, 1413, 1462, 1514, 1567, 1622, 1679, 1738, 1799, 1862,
    1928, 2035, 2107, 2181, 2257, 2336, 2418, 2503,
]

# Standard 83 GMRS/FRS DCS privacy codes (39..121), octal values
GMRS_DCS_CODES: list[int] = [
    0o023, 0o025, 0o026, 0o031, 0o032, 0o043, 0o047, 0o051, 0o054, 0o065,
    0o071, 0o072, 0o073, 0o074, 0o114, 0o115, 0o116, 0o125, 0o131, 0o132,
    0o134, 0o143, 0o152, 0o155, 0o156, 0o162, 0o165, 0o172, 0o174, 0o205,
    0o223, 0o226, 0o243, 0o244, 0o245, 0o251, 0o261, 0o263, 0o265, 0o271,
    0o306, 0o311, 0o315, 0o331, 0o343, 0o346, 0o351, 0o364, 0o365, 0o371,
    0o411, 0o412, 0o413, 0o423, 0o431, 0o432, 0o445, 0o464, 0o465, 0o466,
    0o503, 0o506, 0o516, 0o532, 0o546, 0o565, 0o606, 0o612, 0o624, 0o627,
    0o631, 0o632, 0o654, 0o662, 0o664, 0o703, 0o712, 0o723, 0o731, 0o732,
    0o734, 0o743, 0o754,
]


# Repeater-only CTCSS codes (122..134) in 0.1 Hz units (Manual p. 34)
REPEATER_CTCSS_TENTHS: list[int] = [
    693, 1598, 1655, 1713, 1773, 1799, 1835, 1899, 1966, 1995, 2065, 2291, 2541,
]

# Repeater-only DCS codes (135..155), octal values (Manual p. 34)
REPEATER_DCS_CODES: list[int] = [
    0o036, 0o053, 0o122, 0o145, 0o212, 0o225, 0o246, 0o252, 0o255, 0o266,
    0o274, 0o325, 0o332, 0o356, 0o446, 0o452, 0o454, 0o455, 0o462, 0o523,
    0o526,
]


def decode_tone(val: int) -> str:
    hi4 = (val >> 12) & 0xF
    lo12 = val & 0x0FFF
    if hi4 == 0xF:
        return "OFF" if val == 0xFFFF else f"OFF (0x{val:04x})"
    if hi4 in (0x0, 0xC):
        hz = lo12 / 10.0
        if lo12 in GMRS_CTCSS_TENTHS:
            ct_str = f" (CT={GMRS_CTCSS_TENTHS.index(lo12) + 1})"
        elif lo12 in REPEATER_CTCSS_TENTHS:
            ct_str = f" (REP CT={REPEATER_CTCSS_TENTHS.index(lo12) + 122})"
        else:
            ct_str = ""
        tag = "" if hi4 == 0xC else " [hi=0]"
        return f"CTCSS {hz:.1f}Hz{ct_str}{tag}"
    if hi4 == 0xD:
        if lo12 in GMRS_DCS_CODES:
            dcs_str = f" (DCS={GMRS_DCS_CODES.index(lo12) + 39})"
        elif lo12 in REPEATER_DCS_CODES:
            dcs_str = f" (REP DCS={REPEATER_DCS_CODES.index(lo12) + 135})"
        else:
            dcs_str = ""
        return f"DCS D{lo12:03o}N{dcs_str}"
    if hi4 == 0xE:
        return f"DCS D{lo12:03o}I"
    return f"RAW 0x{val:04x}"


def decode_flags(b12: int, b13: int, b14: int, b15: int) -> str:
    parts = []
    if b12 & 0x40:
        parts.append("0.5W-FRS")
    else:
        parts.append("5W")
    if b12 & 0x10:
        parts.append("Repeater")
    if b12 & 0x02:
        parts.append("Wide(25kHz)")
    else:
        parts.append("Narrow(12.5kHz)")
    rem = b12 & ~0x52
    if rem:
        parts.append(f"unk=0x{rem:02x}")
    if b13 != 0x00:
        parts.append(f"DualWatch=CH{b13}")
    if (b14, b15) != (0xFF, 0xFF):
        parts.append(f"pad={b14:02x} {b15:02x}")
    return ", ".join(parts)


def decode_dump(data: bytes) -> None:
    print(f"=== Rocky Talkie 5W GMRS Dump ({len(data)} bytes) ===\n")

    # 1. Header / Band limits / Model tag (0x0000..0x001F)
    if len(data) >= 0x20:
        magic0 = data[0x00]
        lo_mhz, hi_mhz = struct.unpack("<HH", data[0x01:0x05])
        model_tag = data[0x18:0x20].rstrip(b"\x00\xff").decode("ascii", errors="replace")
        print("--- 0x0000..0x001F: Header & Band Limits ---")
        print(f"  0x0000 magic:       0x{magic0:02x} ({chr(magic0)!r})")
        print(f"  0x0001..04 band:    {lo_mhz} MHz .. {hi_mhz} MHz")
        print(f"  0x0018..1c tag:     {model_tag!r} ({data[0x18:0x1d].hex(' ')})")
        print()

    # 2. Settings block (0x00A0..0x00AF)
    if len(data) >= 0xB0:
        s = data[0xA0:0xB0]
        print("--- 0x00A0..0x00AF: Settings Block (mirrored to SRAM @ 0x0910) ---")
        print(f"  raw: {s.hex(' ')}")
        print(f"  0x00a0 magic:       0x{s[0]:02x} ({chr(s[0])!r})")
        print(
            f"  0x00a1 flags0:      0x{s[1]:02x} ({s[1]:08b})  "
            f"[bit5=RogerBeep: {'ON' if (s[1] & 0x20) else 'OFF'}, "
            f"bit2=ChannelLock: {'ON' if (s[1] & 0x04) else 'OFF'}, "
            f"bit1=Repeaters: {'ON' if (s[1] & 0x02) else 'OFF'}]"
        )
        print(
            f"  0x00a2 flags1:      0x{s[2]:02x} ({s[2]:08b})  "
            f"[bit7=WXAlert: {'ON' if (s[2] & 0x80) else 'OFF'}]"
        )
        print(f"  0x00a3 vol/sq:      0x{s[3]:02x} ({s[3]:08b})  [low4=Volume: {s[3] & 0x0F}, hi4={s[3] >> 4} (likely Squelch)]")
        print(f"  0x00a4 flags2:      0x{s[4]:02x} ({s[4]:08b})")
        print(f"  0x00a5:             0x{s[5]:02x} ({s[5]})")
        print(f"  0x00a6..08:         {s[6:9].hex(' ')}")
        print(f"  0x00a9:             0x{s[9]:02x} ({s[9]})  [likely TOT=60s or timeout]")
        print(f"  0x00aa:             0x{s[10]:02x}")
        print(f"  0x00ab cur_ch_idx:  0x{s[11]:02x} ({s[11]} -> CH {s[11] + 1})")
        print(f"  0x00ac wx_ch_idx:   0x{s[12]:02x} ({s[12]} -> WX {s[12] + 1})")
        print(f"  0x00ad:             0x{s[13]:02x}")
        print(f"  0x00ae:             0x{s[14]:02x} ({s[14]})  [candidate: Volume / Squelch / WX ch]")
        print(f"  0x00af auto_off36h: 0x{s[15]:02x} ({'Disabled' if s[15] == 0x00 else 'Enabled (36h)'})")
        print()

    # 3. Channels (0x00B0..0x08AF = 128 x 16-byte slots)
    print("--- 0x00B0..0x08AF: Channel Table (128 x 16-byte slots) ---")
    print(f"{'Slot':>4s}  {'Label':<6s}  {'Addr':<6s}  {'RX MHz':>10s}  {'TX MHz':>10s}  {'RX Tone':<22s}  {'TX Tone':<22s}  Flags")
    end_ch = min(len(data), 0x08B0)
    for slot, addr in enumerate(range(0x00B0, end_ch, 16), start=1):
        blk = data[addr : addr + 16]
        if blk == b"\xff" * 16:
            continue
        rxf, rxt, txf, txt = (
            struct.unpack("<I", blk[0:4])[0],
            struct.unpack("<H", blk[4:6])[0],
            struct.unpack("<I", blk[6:10])[0],
            struct.unpack("<H", blk[10:12])[0],
        )
        if 1 <= slot <= 22:
            label = f"CH {slot:02d}"
        elif 114 <= slot <= 121:
            label = f"RP {slot - 114 + 15:02d}"
        else:
            label = f"S{slot:03d}"
        print(
            f"{slot:4d}  {label:<6s}  0x{addr:04x}  "
            f"{rxf / 100_000:10.5f}  {txf / 100_000:10.5f}  "
            f"{decode_tone(rxt):<22s}  {decode_tone(txt):<22s}  "
            f"{decode_flags(blk[12], blk[13], blk[14], blk[15])}"
        )

    # 4. SRAM boundary check
    if len(data) >= 0x0930:
        m0 = data[0x0000:0x0030] == data[0x08E0:0x0910]
        ma = data[0x00A0:0x00B0] == data[0x0910:0x0920]
        m9 = data[0x0090:0x00A0] == data[0x0920:0x0930]
        print("\n--- 0x08E0+: Live ARM Cortex-M SRAM Boundary ---")
        print(f"  Mirror 0x0000..002F == 0x08E0..090F: {m0}")
        print(f"  Mirror 0x00A0..00AF == 0x0910..091F: {ma}")
        print(f"  Mirror 0x0090..009F == 0x0920..092F: {m9}")


def diff_dumps(a: bytes, b: bytes) -> None:
    n = min(len(a), len(b))
    diffs = [(i, a[i], b[i]) for i in range(n) if a[i] != b[i]]
    print(f"Found {len(diffs)} differing byte(s) in 0x0000..0x{n:04x}:")
    for addr, va, vb in diffs:
        # Highlight EEPROM region vs live SRAM
        region = "EEPROM" if addr < 0x08E0 else "SRAM"
        xor = va ^ vb
        print(
            f"  [{region:<6s}] 0x{addr:04x}: 0x{va:02x} ({va:08b}) -> 0x{vb:02x} ({vb:08b})  "
            f"changed_bits=0x{xor:02x} ({xor:08b})"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Decode or diff Rocky Talkie 5W GMRS EEPROM dumps.")
    parser.add_argument("file", help="Primary .bin dump file")
    parser.add_argument("--diff", help="Second .bin dump file to diff against")
    args = parser.parse_args()

    a = Path(args.file).read_bytes()
    if args.diff:
        b = Path(args.diff).read_bytes()
        diff_dumps(a, b)
    else:
        decode_dump(a)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
