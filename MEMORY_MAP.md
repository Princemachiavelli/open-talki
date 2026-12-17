# Rocky Talkie 5W GMRS — Decoded Memory Map & CHIRP Comparison

- **Source Dump:** [`rocky_talkie_5w_eeprom.bin`](./rocky_talkie_5w_eeprom.bin) (`0x0000`–`0x1000`, 4,096 bytes)
- **Captured Radio State:** `CH = 17`, `CT = 3` (CTCSS 74.4 Hz), Key Lock = ON, Weather Icon = ON, High Power Mode
- **Decoder Tool:** [`decode-eeprom.py`](./decode-eeprom.py) (`./decode-eeprom.py rocky_talkie_5w_eeprom.bin` or `--diff a.bin b.bin`)

---

## CHIRP Compatibility Assessment (IMPORTANT)

> **WARNING: NO existing CHIRP driver matches the Rocky Talkie 5W GMRS memory layout exactly. Do NOT attempt to upload/write using any existing CHIRP driver** — mismatched offsets would overwrite factory RF calibration tables (`0x0000`–`0x009F`) or settings (`0x00A0`–`0x00AF`).

Comparing all 215 drivers in `kk7ds/chirp` shows the Rocky Talkie 5W GMRS belongs to the **iRadio / Radtel / Retevis RB15 protocol family**, but uses a **unique Rocky Talkie memory map and tone encoding**:

| CHIRP Driver | Baud | Block | Protocol Match | Why It Does **NOT** Match Exactly |
|---|---:|---:|---|---|
| **`iradio_uv_5118.py`** *(closest)* | `9600` | `0x10` | Same `R`/`W` + `sum & 0xFF`, same little-endian `ul32`/`ul16` 16-byte channel struct | Requires `magic_enter = b"93\x05\x10\x81"`, adds `+0x0340` to all addresses, settings at `0x0039`, channels at `0x0050`, different tone high nibble (`0x1`/`0x2`/`0x3` vs Rocky Talkie `0xC`/`0xD`/`0xF`). |
| **`retevis_rb15.py`** | `9600` | `0x10` | Same `R`/`W` + `sum & 0xFF` | Requires `magic = b"21\x05\x10x"`, **big-endian** `u32`/`u16` frequencies/tones, settings at `0x0162`, channels at `0x0170`. |
| **`iradio_uv_5118plus.py`** | `115200` | `0x80` | Same family (`0x06` ACK, `checksum_8bit`) | Different baud, `0x80` block size, `magic_enter = b"58\x05\x10\x82"`, write opcode `'I'`, different offsets. |
| **`radtel_rt880g.py`** | `115200` | `0x400` | Same family | Different baud, `0x400` block size, `magic_enter = b"4R\x05\x10\x9b"`, different offsets. |
| **`ksun_m6.py`** | `4800` | `0x10` | Same `R` 16-byte read | `4800` baud, `(+2)` checksum offset, different layout. |

**Conclusion:** Supporting this radio in CHIRP requires a **new, dedicated driver** (which can be modeled cleanly on `iradio_uv_5118.py` with the Rocky Talkie 5W offsets and tone encoding below).

---

## Overall Memory Map (`0x0000`–`0x1000`)

| Address Range | Size | Region | Notes |
|---|---:|---|---|
| `0x0000`–`0x001F` | 32 B | **Header, Band Limits & Model Tag** | `0x0000 = 0x54 ('T')`; `0x0001..04 = 400..480 MHz` (`ul16`); `0x0018..1C = "RLGE="` |
| `0x0020`–`0x002F` | 16 B | **RF / Baseband Config** | Copied to SRAM `0x0900..090F` |
| `0x0030`–`0x008F` | 96 B | **RF Calibration Tables (6 × 16 B)** | TX power (High @ `0x0030`, Low @ `0x0040`), deviation/gain curves across 16 UHF points |
| `0x0090`–`0x009F` | 16 B | **Squelch Threshold Table** | 10 RSSI levels + noise/glitch thresholds; copied to SRAM `0x0920..092F` |
| `0x00A0`–`0x00AF` | 16 B | **Radio Settings Struct** | Copied to SRAM `0x0910..091F`; includes active channel (`0x00AB = 0x10` → CH 17) |
| `0x00B0`–`0x020F` | 352 B | **GMRS Channels 1–22** | 22 × 16-byte channel records (Slots 1–22) |
| `0x0210`–`0x07BF` | 1,456 B | **Unused Channel Slots** | 91 × 16-byte `0xFF`-filled slots (Slots 23–113) |
| `0x07C0`–`0x083F` | 128 B | **GMRS Repeater Channels 15R–22R** | 8 × 16-byte records (Slots 114–121), RX `462.550–462.725`, TX `+5.000 MHz` (`467.550–467.725`) |
| `0x0840`–`0x08CF` | 144 B | **Unused Channel Slots** | 9 × 16-byte `0xFF`-filled slots (Slots 122–130) |
| `0x08D0`–`0x08DF` | 16 B | **10-Point LUT** | `00 01 01 03 04 05 07 0a 0d 0f ff ff ff ff ff ff` (likely volume/battery/RSSI curve) |
| `0x08E0`–`0x0FFF` | 1,824 B | **Out-of-Bounds → Live ARM Cortex-M SRAM** | Runtime mirrors of `0x0000..002F`, `0x00A0..00AF`, `0x0090..009F`; live UART RX/TX buffers (`0x093A`, `0x094E`); SRAM pointers (`0x20001090`); Thumb return addresses (`0x0800xxxx`) on the CPU call stack |

---

## 16-Byte Channel Record Layout (`0x00B0` + `(slot - 1) * 16`)

```c
struct rt5w_channel {
    uint32_t rxfreq;    // 0x00..0x03: Little-endian, in 10 Hz units (e.g. 46260000 = 462.60000 MHz)
    uint16_t rxtone;    // 0x04..0x05: CONFIRMED Little-endian RX CTCSS/DCS code (verified REP 15 RX=CT1 -> 0xC29E)
    uint32_t txfreq;    // 0x06..0x09: Little-endian, in 10 Hz units
    uint16_t txtone;    // 0x0A..0x0B: CONFIRMED Little-endian TX CTCSS/DCS code (verified REP 15 TX=CT2 -> 0xC2CF)
    uint8_t  flags;     // 0x0C: Bitfield (0x40=0.5W FRS, 0x10=Repeater, 0x02=Wide 25kHz [0=Narrow 12.5kHz])
    uint8_t  dualwatch; // 0x0D: CONFIRMED Per-channel Dual-Watch B channel (0x00 = OFF, 1..22 = 1-based CH; e.g. CH5->0x03, CH22->0x06; B's tone/BW are stored directly in B's own channel slot)
    uint8_t  pad[2];    // 0x0E..0x0F: 0xFF 0xFF
};
```

### Tone Encoding (`rxtone` / `txtone`, `uint16_t` little-endian)

Verified directly against your live radio (`CH 17` = `CT 3`):

| High Nibble (`val >> 12`) | Low 12 Bits (`val & 0x0FFF`) | Meaning | Observed Example |
|---|---|---|---|
| `0xF` | `0xFFF` or `0x000` | **OFF / None** (`0xFFFF` factory default, `0xF000` user-cleared) | Ch 1–9 (`0xffff`), Ch 16 (`0xf000`) |
| `0xC` | `freq_Hz * 10` (decimal) | **CTCSS** (user-set) | **Ch 17 (`0xc2e8`) → `0x2e8 = 744` → `74.4 Hz` (`CT = 3`)** |
| `0x0` | `freq_Hz * 10` (decimal) | **CTCSS** (factory/alternate flag) | Ch 22 (`0x029e`) → `0x29e = 670` → `67.0 Hz` (`CT = 1`) |
| `0xD` | Octal DCS code (9-bit) | **DCS Normal (`DxxxN`)** | **Ch 10 & Ch 18 (`0xd07c` → `D174N` = `DCS 67`), Ch 5 (`0xd1ec` → `D754N` = `DCS 121`)** |
| `0xE` *(inferred)* | Octal DCS code (9-bit) | **DCS Inverted (`DxxxI`)** | *(unobserved in current dump)* |

### Channel Flags Byte (`offset 0x0C`)
- `bit 6` (`0x40`): **Low Power (0.5 W) / FRS-restricted** — set on GMRS/FRS Ch 8–14 (`0x0120`–`0x0180`); `0` = 5 W High Power
- `bit 4` (`0x10`): **Repeater Channel** — set on GMRS Repeater Ch 15R–22R (`0x07C0`–`0x0830`)
- `bit 1` (`0x02`): **CONFIRMED: Bandwidth** — `0` = **Narrowband (12.5 kHz, default)**, `1` = **Wideband (25 kHz)** (verified on CH 5 `0x00FC` and REP 15 `0x07CC`: `0x10 → 0x12`)

---

## Settings Block (`0x00A0`–`0x00AF`, mirrored to SRAM `0x0910`–`0x091F`)

Raw bytes captured at `CH=17, CT=3, Locked, Weather icon, High Power`:
```text
Offset: 00 01 02 03 04 05 06 07 08 09 0A 0B 0C 0D 0E 0F
Bytes:  54 16 81 46 41 0a 00 00 00 3c 00 10 09 ff 07 ff
```

| EEPROM | SRAM Mirror | Mask / Bits | Observed Values | Value Range & Status |
|---|---|---|---|---|
| `0x00A0` | `0x0910` | `bits 7:0` | `0x54` (`'T'`) | Settings header magic (matches `0x0000 = 0x54`) |
| **`0x00A1`** | **`0x0911`** | **`bit 1` (`0x02`)** | `0x32` / `0x30` | **CONFIRMED: Repeater Channels (15R–22R) Enable** — `1` = Enabled, `0` = Disabled |
| **`0x00A1`** | **`0x0911`** | **`bit 2` (`0x04`)** | `0x16` / `0x12` | **CONFIRMED: Channel/Key Lock** — `0` = Unlocked, `1` = Locked (verified `1→0→1→0`) |
| **`0x00A1`** | **`0x0911`** | **`bit 5` (`0x20`)** | `0x12` / `0x32` | **CONFIRMED: Transmit Beep (Roger Beep)** — `0` = OFF, `1` = ON |
| `0x00A1` | `0x0911` | `bits 7:6, 4:3, 0` | `bit 4 = 1` | Remaining bits (bit 4 = `1`; likely Key Beep / Power Save) |
| **`0x00A2`** | **`0x0912`** | **`bit 7` (`0x80`)** | `0x81` / `0x01` | **CONFIRMED: NOAA Weather Alerts** — `1` = Enabled, `0` = Disabled |
| `0x00A2` | `0x0912` | `bits 6:0` | `0x01` (`_0000001`) | Other flags (bit 0 = `1`; untested yet) |
| **`0x00A3`** | **`0x0913`** | **`bits 3:0` (`0x0F`)** | `6, 5, 0, 2, 10` | **CONFIRMED: Volume Level** — range `0–10` (`0x0`–`0xA`; verified `6, 5, 0, 2, 10`) |
| `0x00A3` | `0x0913` | `bits 7:4` (`0xF0`) | `0x4` (`4`) | Likely Squelch Level (same nibble packing as `retevis_rb15.py`) |
| `0x00A4` | `0x0914` | `bits 7:0` | `0x41` (`01000001`) | Flags / numeric setting (untested yet) |
| `0x00A5` | `0x0915` | `bits 7:0` | `0x0A` (`10`) | Numeric setting (e.g., backlight timer = 10s, or 10 WX channels) |
| `0x00A6`–`0x00A8` | `0x0916`–`0x0918` | `bits 7:0` | `00 00 00` | Reserved / off settings |
| `0x00A9` | `0x0919` | `bits 7:0` | `0x3C` (`60`) | Likely **TOT = 60 s** (Time-Out Timer) |
| `0x00AA` | `0x091A` | `bits 7:0` | `0x00` | Unknown / upper byte of channel or mode |
| **`0x00AB`** | **`0x091B`** | **`bits 7:0`** | `0x10`, `0x11`, `0x0B`, `0x74` | **CONFIRMED: Active Channel Index (0-based)** — `0x00–0x15` = CH 1–22; `0x71–0x78` = Repeaters 15R–22R (verified `CH 17=0x10`, `CH 18=0x11`, `CH 12=0x0B`, mid-scan `RP 18=0x74`) |
| **`0x00AC`** | **`0x091C`** | **`bits 7:0`** | `0x09`, `0x01`, `0x0A` | **CONFIRMED: NOAA Weather Channel Index (0-based)** — `0x00` = WX 1 … `0x0A` = WX 11 (verified `WX 2 = 0x01`, `WX 11 = 0x0A`) |
| `0x00AD` | `0x091D` | `bits 7:0` | `0xFF` | Unused / unset |
| `0x00AE` | `0x091E` | `bits 7:0` | `0x07` (`7`) | Candidate: NOAA WX channel (1–11) or Dual-Watch setting |
| **`0x00AF`** | **`0x091F`** | **`bits 7:0`** | `0xFF`, `0x00`, `0x01` | **CONFIRMED: 36-Hour Auto-Shutoff** — `0x00` = Disabled, `0x01` (or factory `0xFF`) = Enabled |

### How to Pinpoint Exact Setting Bits Safely (Read-Only Diff Workflow)
**Live SRAM vs. EEPROM:** Front-panel changes update the live SRAM settings struct at **`0x0910`–`0x091F`** immediately, and flush back to EEPROM **`0x00A0`–`0x00AF`** on save/power-off.
To identify any setting bit cleanly without ever writing to the radio:
1. Toggle **one** setting on the radio's physical buttons.
2. Re-dump read-only: `./dump-eeprom.py --end 0930 --out after_toggle.bin`
3. Diff against previous dump: `./decode-eeprom.py prev.bin --diff after_toggle.bin`
