# Rocky Talkie 5W GMRS — Hardware Architecture, Software Stack & Firmware Update Analysis

This document summarizes what was directly observed from the live SRAM/EEPROM dump ([`rocky_talkie_5w_eeprom.bin`](./rocky_talkie_5w_eeprom.bin)) and UART probing, along with how the shared iRadio/Radtel hardware and bootloader family operates.

---

## 1. Hardware Architecture (Single-MCU Handheld, No SOM)

There is no System-on-Module (SOM) or Linux/embedded OS. Like other radios in the iRadio / Radtel / Retevis RB15 family, the Rocky Talkie 5W GMRS (FCC ID `2ATSN-RT5WV1`, model tag `"RLGE="`) is a single-MCU handheld design:

- **Microcontroller (ARM Cortex-M0 / M0+ or M3):**
  - **Internal Flash at `0x0800_0000`:** Directly confirmed by Thumb return addresses observed on the live CPU stack in `0x0F00`–`0x0FFF` (odd addresses with bit 0 = 1: `0x0800294d`, `0x08006271`, `0x0800726b`, `0x08007de7`, `0x0800a231`, `0x0800a45f`, `0x0800a551`, `0x0800a9bb`, `0x0800a9c3`). Address clustering indicates a compact ~48–64 KB firmware image.
  - **SRAM at `0x2000_0000`:** Small single-bank SRAM (~4–8 KB; live pointer `0x20001090` observed at `0x09BC` and on the stack).
  - In this ODM ecosystem (iRadio / Quanzhou OEMs), the MCU is typically an STM32F0/F1-compatible ARM Cortex-M part (such as PY32, HK32, GD32, AT32, N32G031, or DP32G030).
- **RF Transceiver:** Typically a single-chip DSP RF transceiver IC (e.g., Beken BK4819 or similar) driven over 3-wire SPI by the MCU, paired with a UHF PA, segment LCD controller, and audio amplifier.
- **USB-C Port:** No USB controller or USB-to-UART bridge chip is populated. The USB-C receptacle's `D+` and `D−` pins are wired directly to the MCU's **3.3 V TTL UART** TX/RX pins (`D+` = Radio TX, `D−` = Radio RX), with a standard `Rd` pull-down on CC for 5 V USB charging.
- **Non-Volatile Storage + SRAM Shadow Buffer:**
  - On boot, the MCU loads the 2,272-byte configuration block (`0x0000`–`0x08DF`) from non-volatile Flash/EEPROM into a contiguous SRAM shadow buffer.
  - Normal-mode `0x52` (`'R'`) and `0x57` (`'W'`) commands read/write directly into this SRAM buffer (which is why reading past `0x08DF` linearly exposes live SRAM at `0x08E0`–`0x0FFF`, and why uncommitted `0x57` writes appear on the LCD immediately but revert on power-cycle unless committed via `magic_exit` `50 30 05 EE 73`).

---

## 2. Software Stack (Bare-Metal C, Not an RTOS)

All evidence from the `0x08E0`–`0x0FFF` SRAM snapshot points cleanly to **bare-metal C** (classic super-loop + interrupt handlers), **not** an RTOS (such as FreeRTOS or Zephyr):

- **Static, flat SRAM layout:**
  - `0x0000`–`0x08DF` (2,272 B): Configuration/channel shadow buffer (`header`, RF calibration, settings, 130 channel slots, 10-point LUT).
  - `0x08E0`–`0x0939`: Runtime copies of header (`0x08E0`), RF config (`0x0900`), live settings (`0x0910`), and squelch table (`0x0920`).
  - `0x093A`–`0x094D` (20 B): Fixed UART RX packet buffer (`57 <hi> <lo> <16B> <cs8>`).
  - `0x094E`–`0x0961` (20 B): Fixed UART TX response buffer (`52 <hi> <lo> <16B> <cs8>`).
  - `0x0962`–`0x0EFF`: Small zero-initialized BSS / globals.
  - `0x0F00`–`0x0FFF`: Single main stack (`MSP`).
- **No RTOS structures:** There are no per-task stacks, Task Control Blocks (TCBs), or heap allocator metadata anywhere in SRAM.
- **Execution model:** Standard bare-metal firmware for this family initializes clocks/GPIO/LCD/RF IC on boot, loads the config buffer into SRAM, and runs a polling super-loop handling keypad input, squelch/RSSI, dual-watch timing, NOAA weather alerts, and UART command dispatch triggered by the UART RX ISR.

---

## 3. Firmware Update Process (`"UP"` Bootloader Mode)

> **WARNING:** Do **not** send erase (`0x39`) or flash-write (`0x57`) commands in `"UP"` mode without an official firmware image. Doing so can erase the radio's application firmware and brick the device.

In the iRadio / Radtel RT-890 family (see `DualTachyon/radtel-rt-890-flasher`, `RT-890-UART.cs`), firmware updates work via a resident UART bootloader:

1. **Resident Bootloader:** A small (~4–8 KB) UART bootloader sits at the bottom of internal Flash (`0x0800_0000`), separate from the main radio application.
2. **Entering `"UP"` Mode:** Holding both **`Vol +` and `Vol −`** while powering on stops execution in the bootloader instead of jumping to the main application. The LCD displays `"UP"` and the bootloader opens the UART at **`38400 8N1`** (same 3.3 V `D+`/`D−` pins).
3. **Erase & Flash Streaming Protocol (`38400 8N1`, 8-bit additive checksum, `0x06` ACK / `0xFF` NAK):**
   - **Erase application flash:** Host sends a 5-byte `0x39` erase command (`39 <b1> <b2> 55 <cs8>` on RT-890) → bootloader erases the application flash region and replies `0x06` ACK.
   - **Write 128-byte firmware blocks:** Host streams the firmware binary (often XOR-obfuscated on the wire in iRadio vendor flashers) using 132-byte `0x57` (`'W'`) packets: `57 <addr_hi> <addr_lo> <data[128]> <cs8>` → bootloader programs each 128-byte chunk and replies `0x06` ACK.
   - **Boot application:** Power-cycling (or a bootloader exit command) boots the newly flashed application firmware.
4. **Readout Protection:**
   - `0x52` (`'R'`) is **disabled** in `"UP"` mode (returns `0xFF`), preventing firmware dumps over UART.
   - MCUs in this class typically also enable hardware SWD Flash readout protection (`RDP`), so firmware binaries are generally not extractable over UART/SWD without an official vendor `.bin` update package.
