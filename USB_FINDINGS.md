# Rocky Talkie 5W GMRS — USB-C Investigation Findings

- **Device:** Rocky Talkie 5W GMRS (Expedition Radio, FCC ID `2ATSN-RT5WV1`, LedgeTech LLC)
- **Host:** Apple Silicon Mac (`macOS 26.7.4`, `AppleT8122USBXHCI`, `Port-USB-C@2` / `left-front`)
- **Date:** 2026-12-16
- **Tooling:** [`probe-usb.py`](./probe-usb.py) (Nix shebang script using `pyusb`/`libusb1`, `pyserial`, `ioreg`, and `/usr/bin/log`)

---

## Executive Summary

1. **No standard USB device enumerates** in either normal mode or the undocumented `"UP"` mode (`libusb`, `lsusb`, `system_profiler SPUSBHostDataType`, and `/dev/cu.*` show 0 devices; macOS Accessory Security never displays an "Allow accessory to connect?" prompt because enumeration fails before a VID/PID can be read).
2. **The USB-C port is NOT passive/floating on D+/D−.** The Mac's xHCI host controller (`usb-drd1-port-hs`) consistently detects USB 2.0 D+/D− attach events whenever the radio is powered on.
3. **Undocumented Bootloader / Update Mode discovered:** Holding **both `Vol +` and `Vol −`** while powering on displays **`"UP"`** on the screen and dramatically changes the electrical behavior on D+/D−.
4. **Both USB-C plug orientations (`CC1` and `CC2`) behave identically**, ruling out a single-sided connector or orientation issue.

---

## Detailed Observations

### 1. USB-C / CC Physical Layer (`Port-USB-C@2`)
- **Connection:** Detected reliably as `Role/Type=Device` (`ConnectionActive=True`).
- **USB-PD:** None (`SOP` absent). Uses plain 5 V USB-C `Rd` (5.1 kΩ) pull-down signaling.
- **Orientation:** Verified on both `PlugOrientation=1` (`CC1`) and `PlugOrientation=2` (`CC2`) with identical USB 2.0 D+/D− behavior (confirming A6/B6 and A7/B7 are tied together properly on the receptacle).
- **macOS Accessory Security (TRM):** `TRM_Profile="Ask for New Accessories"`, `TRM_State="Limited"`, `TRM_IdentificationRestricted=False`. Because identification is *not* restricted, macOS permits `SET_ADDRESS` and descriptor reads prior to prompting; enumeration is failing on the wire before identification completes.

### 2. Radio States vs. xHCI (`usb-drd1-port-hs`) Behavior

| Radio State | `USB2` Active | `connect` counter | `addr_fail` / `enum_fail` | Observed Kernel Behavior |
|---|---|---|---|---|
| **Powered OFF** (plugged in) | `No` | Static | Static | CC active only (charging); D+/D− idle low/silent. |
| **Powered ON (Normal mode)** | `Yes` | `+8` per power-on | `+8` per power-on | Passes USB Reset, reaches `AppleUSBXHCICommandRing::setAddress`, fails 8× with **xHCI Completion Code 4 (`USB Transaction Error`)** (`createDevice` returns `0xe00002bc`), then stops (`disconnect: persistent enumeration failures`). |
| **Powered ON + `Vol +` & `Vol −` (`"UP"` mode)** | `Yes` (pulsing) | **Climbs nonstop (~1–2/sec; observed `42 → 354`)** | **Frozen at `42` (+0)** | **Never reaches `setAddress`.** Fails during USB Reset/debounce every ~554 ms (`persistent enumeration failures`), drops (`port_status` `0x0105 → 0x0005`), and re-triggers a fresh connect ~152 ms later continuously. |

### 3. Representative Kernel Log Excerpts

**Normal mode (`18:33:05`):**
```text
IOPortTransportStateUSB2::setActive(): [Port-USB-C@2: USB2] active: YES
AppleUSBXHCICommandRing::setAddress: completed with result code 4
usb-drd1-port-hs@01100000: AppleUSBHostPort::createDevice: failed to create device (0xe00002bc)
... (8 attempts) ...
usb-drd1-port-hs@01100000: AppleUSBHostPort::disconnect: persistent enumeration failures
```

**`"UP"` mode (`18:36:07`–`18:39:58`, `addr_fail` stays at `42`):**
```text
IOPortTransportStateUSB2::setActive(): [Port-USB-C@2: USB2] active: YES
... (8 rapid reset backoffs: 214ms..584ms, NO setAddress calls) ...
usb-drd1-port-hs@01100000: AppleUSBHostPort::disconnect: persistent enumeration failures
... (repeats every ~700ms: ~554ms attempt + ~152ms gap; port_status toggles 0x0105 <-> 0x0005) ...
```

---

## Interpretation & Hypotheses

### Hypothesis A — Raw 3.3 V TTL UART (Factory Programming / Bootloader) on USB-C D+/D− *(Most Likely)*
- Many handheld GMRS/UHF radios omit an internal USB-to-UART bridge and wire the MCU's **3.3 V UART TX/RX directly to USB-C D+ and D−** for factory flashing/programming cables.
- **Explains Normal mode:** When the radio powers on, UART TX idles **steadily HIGH (~3.3 V)**. The Mac's xHCI controller mistakes 3.3 V on D+ (or D−) for a USB Full/Low-Speed attach pull-up, finishes USB Reset, sends `SET_ADDRESS`, gets no USB handshake (**code 4**), retries 8×, and stops.
- **Explains `"UP"` mode:** In firmware-update mode, the bootloader periodically **transmits a sync/beacon frame** (e.g., `0x55`, `'C'`, or a vendor handshake) every few hundred milliseconds. Each LOW start/data bit during/after USB Reset looks to xHCI like a disconnect (`port_status` `261 → 5`), preventing enumeration from ever reaching `SET_ADDRESS` (`addr_fail` stays frozen) and re-triggering a new connect (`42 → 354`) every cycle.

### Hypothesis B — Real USB Bootloader Failing Negotiation / Watchdog-Looping *(Less Likely, Easy to Rule Out)*
- Possible if `"UP"` mode enables a real USB peripheral that fails on direct Apple Silicon USB-C-to-C negotiation or resets rapidly on VBUS/clock errors.

### 4. USB-C → USB-A via Hub Test (`18:49`)
- Connected via a Realtek USB 3.2/2.1 hub (`0bda:0411` / `0bda:5411`, which enumerated cleanly at 5 Gbps / 480 Mbps and was policy-authorized by macOS).
- **Result on `AppleUSB20HubPort@01140000` (Hub Port 4):** Identical behavior — **no USB device enumerated**, `kPortStatConnectCount=166` climbing rapidly (~every 423–452 ms: `AppleUSBHostPort::disconnect: persistent enumeration failures`), `kPortStatAddressFailureCount=1`, `kPortStatEnumerationFailureCount=1`.
- **Conclusion:** Completely rules out a direct Apple Silicon USB-C-to-C negotiation quirk or cable issue. The radio's USB-C D+/D− lines in `"UP"` mode do **not** speak USB — they are almost certainly a **non-USB interface (3.3 V TTL UART or proprietary serial/SWD)** wired directly to USB-C D+/D−.

### 5. Confirmed 3.3 V TTL UART Pinout & Exact `38400 8N1` `"UP"` Bootloader (`19:49`–`19:52`)
- Connected a 3.3 V CH340 USB-UART adapter (`/dev/cu.usbserial-1140`) via a stripped USB-C→A cable (VBUS disconnected):
  - **Radio TX = Green (`D+`)** → Adapter **RX**
  - **Radio RX = White (`D−`)** → Adapter **TX**
  - **Radio GND = Black (`GND`)** → Adapter **GND**
- Passive sniffing (`sniff-uart.py`) in both Normal and `"UP"` modes was silent — the interface is **host-initiated**.
- Active probing (`probe-uart.py`) in **`"UP"` mode** proved the bootloader UART runs at **exact `38400 8N1`** and immediately replies **`0xFF`** to every unrecognized byte:
  - At **`38400 8N1`** (1.0×): `1B → 1×0xFF`, `3B → 3×0xFF`, `6B → 6×0xFF`, `7B → 7×0xFF`, `8B → 8×0xFF`, `12B → 12×0xFF`
  - At **`57600 8N1`** (1.5×): `12B → 8×0xFF` (`12 / 1.5 = 8`)
  - At **`115200 8N1`** (3.0×): `6B → 2×0xFC`, `12B → 4×0xFC` (`12 / 3 = 4`; and `0xFC = 0b11111100` = 3 low bits @ 115200 = **exact 1-bit start pulse of `0xFF` @ 38400**!)
- This also explains the earlier macOS USB behavior: **Green (`D+`) is the radio's 3.3 V UART TX pin**, which idles HIGH and fooled macOS xHCI into seeing a USB Full-Speed device attach!

### 6. Bootloader Opcode Discovery via 38400 8N1 Single-Byte Oracle (`19:57`–`20:02`)
- Running `probe-38400.py` across 3 independent runs (including after a fresh `"UP"` boot) produced **byte-for-byte identical results**:
  - `0x00`..`0x38` → all `0xFF` (NAK)
  - **`0x39` (`'9'`)** → **5-byte command**: swallows 4 bytes silently (`0x39..0x3C`), then replies `0xFF` (NAK) on byte 5 (`0x3D`)!
  - `0x3E`..`0x56` → all `0xFF` (NAK)
  - **`0x57` (`'W'`)** → **132-byte command**: swallows 131 bytes silently (`0x57..0xD9` = `1 + 2 + 128` bytes!), then replies `0xFF` (NAK) on byte 132 (`0xDA`)! (Classic `W` + 2-byte addr + 128-byte block + 1-byte checksum = 132-byte flash write frame; checksum failed on `0xDA`, returning `0xFF`.)
  - `0xDB`..`0xFF` → all `0xFF` (NAK)
- **Untested start bytes remaining:** Scanned all 133 remaining bytes (`0x3A..0x3C`, `0x58..0xD9`) with `scan-opcodes-38400.py` → **all 133 returned `0xFF`**. Thus `0x39` and `0x57` are the **only two opcodes** in `"UP"` mode.

### 7. Exact Protocol Match: iRadio / Radtel RT-890 Family (`20:06`)
Comparing against CHIRP (`kk7ds/chirp`: `iradio_uv_5118.py`, `iradio_uv_5118plus.py`, `radtel_rt880g.py`) and `DualTachyon/radtel-rt-890-flasher` (`RT-890-UART.cs`) matched the bootloader protocol **byte-for-byte**:
- **Entry combo:** Hold both side keys (`Vol +` & `Vol −`) while powering on (same side-key combo as RT-890 bootloader).
- **Baud rate:** `38400 8N1` (RT-890 uses `115200`; Rocky Talkie 5W uses `38400`).
- **Checksum:** 8-bit additive sum `sum(packet[:-1]) & 0xFF`.
- **Responses:** `0x06` = `ACK`, `0xFF` = `NAK`.
- **Bootloader (`"UP"`) opcodes:**
  - `0x39` (5 bytes: `39 b1 b2 b3 CS`) — corresponds to `Command_EraseFlash` (`39 00 00 55 8e` in RT-890). Probing `39 XX 05 10 CS` returned **`0x06` (`ACK`)**! (**Safety:** never send `b3=0x55` or blindly probe `0x39` in `"UP"` mode.)
  - `0x57` (`'W'`, 132 bytes: `57 addr_hi addr_lo data[128] CS`) — `Command_WriteFlash`.
  - `0x52` (`'R'`) is **disabled** in `"UP"` mode (returns `0xFF`), matching RT-890's `IsBootLoaderMode()`.
- **Normal mode (CONFIRMED FULL R/W + PERSISTENT FLASH COMMIT! — `20:19`–`21:52`):**
  - Baud rate: **`9600 8N1`**.
  - **Enter Programming Mode (`magic_enter`, 5 bytes):** `0x50 ('P'), <b1>, <b2>, 0x10, cs8` — e.g. **`50 30 05 10 95`** (`b"P0\x05\x10\x95"`) → replies **`0x06` (`ACK`)**. *(Bad checksum → `0xFF` NAK; unrecognized `b3` e.g. `0x11` → silence.)*
  - **Read Command (4 bytes, works with or without `magic_enter`):** `0x52 ('R'), addr_hi, addr_lo, sum(bytes[:3]) & 0xFF`
  - **Read Response (20 bytes):** `0x52 ('R'), addr_hi, addr_lo, data[16], sum(bytes[:19]) & 0xFF`
  - **Write Command (20 bytes):** `0x57 ('W'), addr_hi, addr_lo, data[16], sum(bytes[:19]) & 0xFF` → replies **`0x06` (`ACK`)**! Writes directly into the **in-SRAM shadow buffer** (`0x0000`–`0x08DF`), so changes appear immediately on readback and on the radio LCD, **but will revert on power-cycle unless committed via `magic_exit`**. *(Safety: NEVER write calibration `0x0000`–`0x009F` or SRAM `>= 0x08E0`.)*
  - **Exit Programming Mode / Commit to Flash (`magic_exit`, 5 bytes):** `0x50 ('P'), <b1>, <b2>, 0xEE, cs8` — e.g. **`50 30 05 EE 73`** (`b"P0\x05\xEE\x73"`) → **commits the SRAM shadow buffer (`0x0000`–`0x08DF`) to non-volatile Flash and soft-reboots the radio** (UART TX drops briefly `0x00` during reset; screen wakes with startup tone; UART stays quiet until power-cycled; verified persistent across full manual power-cycle for **both** channel records `0x00D0`/`0x00E0` **and** Settings `0x00A0`–`0x00AF` e.g. Volume `2 → 3`).
  - Dumped `0x0000`–`0x1000` (4,096 bytes) cleanly via [`dump-eeprom.py`](./dump-eeprom.py) → saved to [`rocky_talkie_5w_eeprom.bin`](./rocky_talkie_5w_eeprom.bin):
    - `0x0000`–`0x00AF`: Radio settings, calibration tables, model tag `"RLGE="` at `0x0018`.
    - `0x00B0`–`0x011F`: **GMRS Channels 1–7** (`462.5625`–`462.7125 MHz`), 16 bytes/slot (`ul32` RX freq in 10 Hz, `ul16` RX tone, `ul32` TX freq, `ul16` TX tone, 4 B flags).
    - `0x0120`–`0x018F`: **GMRS Channels 8–14** (`467.5625`–`467.7125 MHz`, flag `0x40`).
    - `0x0190`–`0x020F`: **GMRS Channels 15–22** (`462.5500`–`462.7250 MHz`, including configured CTCSS/DCS tones, e.g. `0x029e` = 67.0 Hz on Ch 22).
    - `0x07C0`–`0x083F`: **GMRS Repeater Channels 15R–22R** (`462.5500..462.7250` RX / `467.5500..467.7250` TX, +5 MHz split, flag `0x10`).
    - `0x08E0`–`0x0FFF`: **Out-of-bounds read straight into live ARM Cortex-M SRAM!** Reveals live UART RX/TX buffers (`0x093A`, `0x094E`), SRAM pointers (`0x20001090`), and Thumb flash return addresses on the CPU stack (`0x0800294d`, `0x0800a45f`, `0x0800a551`, `0x08006271` — confirming an ARM Cortex-M MCU with flash at `0x08000000` and SRAM at `0x20000000`).

---

## Recommended Next Steps

1. ~~**Quick test — USB-C to USB-A cable (via a USB 2.0 hub/adapter)**~~ — *Completed; ruled out USB-C host/cable quirk.*
2. **Probe D+/D− as 3.3 V TTL Serial / Logic:**
   - Use a **USB-C breakout board** exposing `D+`, `D−`, and `GND` (keep `VBUS` disconnected or safely regulated; **do not drive 5 V logic into D+/D−**).
   - Measure `D+` and `D−` relative to `GND` with a multimeter or **logic analyzer** (e.g., Saleae / `sigrok-cli`) in both Normal mode and `"UP"` mode to identify which pin is TX (idles ~3.3 V) and measure the baud rate + periodic `"UP"` beacon bytes.
   - Connect a **3.3 V USB-to-UART adapter** (FT232/CP2102/CH340 in 3.3 V mode) to `D+`/`D−`/`GND` and sniff with `pyserial` across standard baud rates (9600, 19200, 38400, 57600, 115200).
