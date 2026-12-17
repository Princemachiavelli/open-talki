# Copyright 2026 Josh Hoffer
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

"""CHIRP driver for the Rocky Talkie 5W GMRS (Expedition Radio).

Hardware / Protocol Notes (FCC ID 2ATSN-RT5WV1, model tag "RLGE="):
  - Interface: Raw 3.3 V TTL UART (9600 8N1) on the USB-C D+/D- pins
    (no built-in USB bridge; requires an external 3.3 V USB-to-UART adapter
    with D+ -> RX, D- -> TX, GND -> GND, VBUS disconnected).
  - Protocol (iRadio family, 8-bit additive checksum sum(pkt[:-1]) & 0xFF):
      * Enter Programming Mode: 50 30 05 10 95 -> 0x06 ACK
      * Read 16-byte block:     52 <hi> <lo> <cs8> -> 52 <hi> <lo> <16B> <cs8>
      * Write 16-byte block:    57 <hi> <lo> <16B> <cs8> -> 0x06 ACK
      * Exit / Commit to Flash: 50 30 05 EE 73 -> commits SRAM buffer to
        non-volatile Flash and soft-reboots the radio.
  - Memory Safety Boundaries:
      * 0x0000-0x009F: Header ("RLGE=") & factory RF calibration (NEVER WRITE).
      * 0x00A0-0x00AF: Radio settings struct (R/W).
      * 0x00B0-0x020F: GMRS Simplex Channels 1-22 (R/W).
      * 0x07C0-0x083F: GMRS Repeater Channels 15R-22R (R/W).
      * 0x08D0-0x08DF: 10-point lookup table (READ-ONLY).
      * >= 0x08E0:     Live ARM Cortex-M SRAM (NEVER READ OR WRITE).
  - Note: Holding both Vol + and Vol - while powering on enters "UP" mode
    (a 38400 8N1 firmware-update bootloader where 0x52 reads are disabled);
    this mode is NOT used by CHIRP.
"""

import logging
import struct

from chirp import bitwise
from chirp import chirp_common
from chirp import directory
from chirp import errors
from chirp import memmap
from chirp import util
from chirp.drivers.iradio_common import enter_programming_mode
from chirp.drivers.iradio_common import exit_programming_mode
from chirp.settings import RadioSetting
from chirp.settings import RadioSettingGroup
from chirp.settings import RadioSettings
from chirp.settings import RadioSettingValueBoolean
from chirp.settings import RadioSettingValueInteger
from chirp.settings import RadioSettingValueList

LOG = logging.getLogger(__name__)

CMD_ACK = b"\x06"
MODEL_TAG = b"RLGE="

MEM_FORMAT = """
struct channel {
  ul32 rxfreq;
  ul16 rxtone;
  ul32 txfreq;
  ul16 txtone;
  u8 unknown_c7:1,
     low_power:1,
     unknown_c5:1,
     is_repeater:1,
     unknown_c3_c2:2,
     wideband:1,
     unknown_c0:1;
  u8 dualwatch;
  u8 pad[2];
};

struct {
  u8 magic;
  ul16 band_lo_mhz;
  ul16 band_hi_mhz;
  u8 unknown_05[19];
  char model_tag[5];
  u8 unknown_1d[3];
} header;

#seekto 0x00A0;
struct {
  u8 magic;
  u8 unknown_a1_hi:2,
     tx_beep:1,
     unknown_a1_b4:1,
     unknown_a1_b3:1,
     key_lock:1,
     repeater_en:1,
     unknown_a1_b0:1;
  u8 wx_alert:1,
     unknown_a2:7;
  u8 squelch_hi:4,
     volume:4;
  u8 unknown_a4[7];
  u8 active_channel;
  u8 wx_channel;
  u8 unknown_ad[2];
  u8 auto_shutoff;
} settings;

struct channel channels[22];

#seekto 0x07C0;
struct channel repeaters[8];
"""

POWER_LEVELS = [
    chirp_common.PowerLevel("High", watts=5.00),
    chirp_common.PowerLevel("Low", watts=0.50),
]

GMRS_FREQS_1_7 = [
    462562500, 462587500, 462612500, 462637500,
    462662500, 462687500, 462712500,
]
GMRS_FREQS_8_14 = [
    467562500, 467587500, 467612500, 467637500,
    467662500, 467687500, 467712500,
]
GMRS_FREQS_15_22 = [
    462550000, 462575000, 462600000, 462625000,
    462650000, 462675000, 462700000, 462725000,
]
GMRS_FIXED_FREQS = (
    GMRS_FREQS_1_7 + GMRS_FREQS_8_14 + GMRS_FREQS_15_22 + GMRS_FREQS_15_22
)

DUALWATCH_LIST = ["Off"] + [f"CH {i}" for i in range(1, 23)]

ACTIVE_CH_NAMES = (
    [f"CH {i}" for i in range(1, 23)] +
    [f"{i}R" for i in range(15, 23)]
)
ACTIVE_CH_VALUES = list(range(0x00, 0x16)) + list(range(0x71, 0x79))

WX_CHANNELS = [
    "WX 1 (162.550 MHz)",
    "WX 2 (162.400 MHz)",
    "WX 3 (162.475 MHz)",
    "WX 4 (162.425 MHz)",
    "WX 5 (162.450 MHz)",
    "WX 6 (162.500 MHz)",
    "WX 7 (162.525 MHz)",
    "WX 8 (161.650 MHz)",
    "WX 9 (161.775 MHz)",
    "WX 10 (161.750 MHz)",
    "WX 11 (162.000 MHz)",
]


def _checksum(data):
    return sum(data) & 0xFF


def _read_block(radio, block_addr, block_size):
    serial = radio.pipe
    cmd = struct.pack(">BH", ord(b"R"), block_addr)
    expected_prefix = cmd
    pkt = cmd + bytes([_checksum(cmd)])

    LOG.debug("Reading block 0x%04x...", block_addr)
    try:
        serial.write(pkt)
        response = serial.read(3 + block_size + 1)
    except Exception as exc:
        raise errors.RadioError(
            "Failed to read block at 0x%04x: %s" % (block_addr, exc)
        )

    if len(response) != 3 + block_size + 1:
        raise errors.RadioError(
            "Short read at 0x%04x (got %d bytes, expected %d)" %
            (block_addr, len(response), 3 + block_size + 1)
        )
    if response[:3] != expected_prefix:
        raise errors.RadioError(
            "Unexpected header at 0x%04x: %s" %
            (block_addr, util.hexprint(response[:3]))
        )
    if response[-1] != _checksum(response[:-1]):
        raise errors.RadioError(
            "Checksum mismatch reading block 0x%04x" % block_addr
        )

    return response[3:-1]


def _write_block(radio, block_addr, block_size):
    serial = radio.pipe
    data = radio.get_mmap()[block_addr:block_addr + block_size]
    if isinstance(data, str):
        data = data.encode("latin1")
    else:
        data = bytes(data)

    cmd = struct.pack(">BH", ord(b"W"), block_addr)
    pkt = cmd + data + bytes([_checksum(cmd + data)])

    LOG.debug("Writing block 0x%04x...", block_addr)
    try:
        serial.write(pkt)
        ack = serial.read(1)
    except Exception as exc:
        raise errors.RadioError(
            "Failed to write block at 0x%04x: %s" % (block_addr, exc)
        )

    if ack != CMD_ACK:
        raise errors.RadioError(
            "No ACK writing block at 0x%04x (got %r)" % (block_addr, ack)
        )


def _verify_live_identity(radio):
    """Read header blocks 0x0000 and 0x0010 to confirm a Rocky Talkie 5W."""
    b0 = _read_block(radio, 0x0000, radio.BLOCK_SIZE)
    b1 = _read_block(radio, 0x0010, radio.BLOCK_SIZE)
    if b0[0] != 0x54 or b1[8:13] != MODEL_TAG:
        raise errors.RadioError(
            "Radio identity mismatch: expected magic 0x54 and tag %r "
            "(got magic=0x%02x tag=%r)" %
            (MODEL_TAG, b0[0], b1[8:13])
        )
    return b0, b1


def do_download(radio):
    """Read-only download of 0x0000-0x08E0 (no magic_exit reboot)."""
    LOG.debug("Starting Rocky Talkie 5W download")
    radio.pipe.timeout = 0.5

    b0, b1 = _verify_live_identity(radio)

    status = chirp_common.Status()
    status.msg = "Cloning from radio"
    status.cur = 2 * radio.BLOCK_SIZE
    status.max = radio._memsize
    radio.status_fn(status)

    data = bytearray(b0)
    data.extend(b1)

    for addr in range(2 * radio.BLOCK_SIZE, radio._memsize, radio.BLOCK_SIZE):
        status.cur = addr + radio.BLOCK_SIZE
        radio.status_fn(status)
        data.extend(_read_block(radio, addr, radio.BLOCK_SIZE))

    return memmap.MemoryMapBytes(bytes(data))


def do_upload(radio):
    """Upload settings & channel blocks only, skipping factory calibration."""
    LOG.debug("Starting Rocky Talkie 5W upload")
    radio.pipe.timeout = 0.5

    mmap = radio.get_mmap()
    if (len(mmap) < radio._memsize or
            mmap[0x0000:0x0001] != b"T" or
            mmap[0x0018:0x001D] != MODEL_TAG or
            mmap[0x00A0:0x00A1] != b"T"):
        raise errors.RadioError(
            "Image does not look like a valid Rocky Talkie 5W memory image; "
            "refusing to upload."
        )

    # Confirm the connected radio is actually a Rocky Talkie 5W before
    # entering programming mode or writing any bytes.
    _verify_live_identity(radio)

    enter_programming_mode(radio.pipe, radio.magic_enter,
                           radio.program_timeout)

    status = chirp_common.Status()
    status.msg = "Uploading to radio"
    total_blocks = sum(
        (end - start) // radio.BLOCK_SIZE for start, end in radio._ranges
    )
    status.max = total_blocks
    done = 0

    for start_addr, end_addr in radio._ranges:
        # Hard guard: never write into calibration (<0x00A0) or SRAM (>=0x08E0)
        if start_addr < 0x00A0 or end_addr > 0x08D0:
            raise errors.RadioError(
                "Refusing to write unsafe range 0x%04x-0x%04x" %
                (start_addr, end_addr)
            )
        for addr in range(start_addr, end_addr, radio.BLOCK_SIZE):
            done += 1
            status.cur = done
            radio.status_fn(status)
            _write_block(radio, addr, radio.BLOCK_SIZE)

    # Commit SRAM shadow buffer (0x0000-0x08DF) to non-volatile Flash and
    # trigger soft reboot.
    exit_programming_mode(radio.pipe, radio.magic_exit)


def _decode_tone(raw):
    """Decode a 16-bit Rocky Talkie tone word to a CHIRP tone tuple."""
    val = int(raw)
    hi = (val >> 12) & 0xF
    lo = val & 0x0FFF

    if val == 0xFFFF or hi == 0xF or val == 0x0000:
        return None, None, None
    if hi in (0xC, 0x0) and lo > 0:
        return "Tone", round(lo / 10.0, 1), None
    if hi == 0xD:
        return "DTCS", int("%o" % lo), "N"

    LOG.warning("Unknown tone word 0x%04x; treating as None", val)
    return None, None, None


def _encode_tone(tone_tuple):
    """Encode a CHIRP tone tuple (mode, val, pol) to a 16-bit tone word."""
    mode, val, _pol = tone_tuple
    if not mode:
        return 0xFFFF
    if mode == "Tone":
        return 0xC000 | int(round(val * 10))
    if mode == "DTCS":
        return 0xD000 | int("%03d" % int(val), 8)
    raise errors.UnsupportedToneError(
        "Unsupported tone mode %r" % (mode,)
    )


@directory.register
class RockyTalkie5WRadio(chirp_common.CloneModeRadio):
    """Rocky Talkie 5W GMRS (Expedition Radio)."""
    VENDOR = "Rocky Talkie"
    MODEL = "5W GMRS"
    BAUD_RATE = 9600

    BLOCK_SIZE = 0x10
    _memsize = 0x08E0
    # Write ONLY settings (0x00A0-0x00AF), GMRS simplex CH 1-22
    # (0x00B0-0x020F), and GMRS repeaters 15R-22R (0x07C0-0x083F).
    # Factory RF calibration (0x0000-0x009F) and LUT (0x08D0-0x08DF) are
    # strictly untouched.
    _ranges = [
        (0x00A0, 0x0210),
        (0x07C0, 0x0840),
    ]

    magic_enter = b"P0\x05\x10\x95"
    magic_exit = b"P0\x05\xEE\x73"
    program_timeout = 0.75

    def get_features(self):
        rf = chirp_common.RadioFeatures()
        rf.has_settings = True
        rf.has_bank = False
        rf.has_name = False
        rf.has_ctone = True
        rf.has_cross = True
        rf.has_rx_dtcs = True
        rf.has_dtcs_polarity = False
        rf.has_tuning_step = False
        rf.can_odd_split = False
        rf.memory_bounds = (1, 30)
        rf.valid_bands = [(462000000, 468000000)]
        rf.valid_modes = ["NFM", "FM"]
        rf.valid_duplexes = ["", "+"]
        rf.valid_power_levels = POWER_LEVELS
        rf.valid_skips = []
        rf.valid_tmodes = ["", "Tone", "TSQL", "DTCS", "Cross"]
        rf.valid_cross_modes = [
            "Tone->Tone", "Tone->DTCS", "DTCS->Tone",
            "->Tone", "->DTCS", "DTCS->", "DTCS->DTCS",
        ]
        rf.valid_dtcs_pols = ["NN"]
        rf.valid_tuning_steps = [5.0, 6.25, 12.5, 25.0]
        return rf

    @classmethod
    def get_prompts(cls):
        rp = chirp_common.RadioPrompts()
        rp.experimental = (
            "This driver for the Rocky Talkie 5W GMRS is experimental and "
            "has been tested on one radio. Please save an unedited backup "
            "CHIRP image (.img) of your first successful download before "
            "uploading any changes."
        )
        rp.info = (
            "The Rocky Talkie 5W GMRS exposes raw <b>3.3 V TTL UART</b> "
            "(9600 8N1) on its USB-C D+/D- pins rather than native USB. "
            "Use an external 3.3 V USB-to-UART adapter (do NOT use 5 V TTL) "
            "with D+ to RX, D- to TX, GND to GND, and VBUS disconnected.<br>"
            "Do not press PTT / transmit while the programming cable is "
            "connected.<br>"
            "Channels 1-22 are GMRS simplex; channels 23-30 are repeaters "
            "15R-22R (+5 MHz TX offset)."
        )
        rp.pre_download = (
            "<ol>"
            "<li>Power the radio ON in Normal mode "
            "(do NOT enter UP mode).</li>"
            "<li>Connect your 3.3 V UART programming cable.</li>"
            "<li>Click OK to download (strictly read-only).</li>"
            "</ol>"
        )
        rp.pre_upload = (
            "<ol>"
            "<li>Power the radio ON in Normal mode "
            "(do NOT enter UP mode).</li>"
            "<li>Connect your 3.3 V UART programming cable.</li>"
            "<li>Click OK to upload. The radio will commit settings to Flash "
            "and soft-reboot automatically.</li>"
            "<li>Power-cycle the radio manually if you plan to download or "
            "upload again.</li>"
            "</ol>"
        )
        return rp

    def process_mmap(self):
        self._memobj = bitwise.parse(MEM_FORMAT, self._mmap)

    def sync_in(self):
        try:
            self._mmap = do_download(self)
        except errors.RadioError:
            raise
        except Exception as exc:
            LOG.exception("Unexpected error during download")
            raise errors.RadioError(
                "Unexpected error communicating with radio: %s" % exc
            )
        self.process_mmap()

    def sync_out(self):
        try:
            do_upload(self)
        except errors.RadioError:
            raise
        except Exception as exc:
            LOG.exception("Unexpected error during upload")
            raise errors.RadioError(
                "Unexpected error communicating with radio: %s" % exc
            )

    def _get_channel_obj(self, number):
        if 1 <= number <= 22:
            return self._memobj.channels[number - 1]
        if 23 <= number <= 30:
            return self._memobj.repeaters[number - 23]
        raise errors.InvalidMemoryLocation(
            "Channel %r out of range (1-30)" % (number,)
        )

    def get_raw_memory(self, number):
        return repr(self._get_channel_obj(number))

    def get_memory(self, number):
        _mem = self._get_channel_obj(number)
        mem = chirp_common.Memory()
        mem.number = number

        if (_mem.rxfreq.get_raw() == b"\xFF\xFF\xFF\xFF" or
                int(_mem.rxfreq) == 0):
            mem.empty = True
            return mem

        mem.freq = int(_mem.rxfreq) * 10
        txfreq = int(_mem.txfreq) * 10

        if txfreq > mem.freq:
            mem.duplex = "+"
            mem.offset = txfreq - mem.freq
        else:
            mem.duplex = ""
            mem.offset = 0

        is_frs_low = (8 <= number <= 14) or bool(_mem.low_power)
        mem.power = POWER_LEVELS[1 if is_frs_low else 0]
        mem.mode = "NFM" if is_frs_low else ("FM" if _mem.wideband else "NFM")

        txtone = _decode_tone(_mem.txtone)
        rxtone = _decode_tone(_mem.rxtone)
        chirp_common.split_tone_decode(mem, txtone, rxtone)

        immutable = ["empty", "freq", "duplex", "offset", "power"]
        if is_frs_low:
            immutable.append("mode")
        mem.immutable = immutable

        dw_idx = int(_mem.dualwatch)
        if dw_idx < 0 or dw_idx >= len(DUALWATCH_LIST):
            dw_idx = 0

        mem.extra = RadioSettingGroup("Extra", "extra")
        rs_dw = RadioSetting(
            "dualwatch",
            "Dual-Watch B Channel",
            RadioSettingValueList(DUALWATCH_LIST, current_index=dw_idx),
        )
        rs_dw.set_doc(
            "Secondary channel monitored in A/B Dual-Watch mode when this "
            "channel is selected as Channel A (Off or CH 1-22)."
        )
        mem.extra.append(rs_dw)

        return mem

    def set_memory(self, mem):
        _mem = self._get_channel_obj(mem.number)

        # Fixed GMRS channels cannot be deleted; enforce expected GMRS freq/tx
        expected_rx = GMRS_FIXED_FREQS[mem.number - 1]
        is_repeater = mem.number >= 23
        is_frs_low = 8 <= mem.number <= 14
        expected_tx = expected_rx + (5000000 if is_repeater else 0)

        _mem.rxfreq = expected_rx // 10
        _mem.txfreq = expected_tx // 10

        txtone, rxtone = chirp_common.split_tone_encode(mem)
        _mem.txtone = _encode_tone(txtone)
        _mem.rxtone = _encode_tone(rxtone)

        _mem.low_power = 1 if is_frs_low else 0
        _mem.is_repeater = 1 if is_repeater else 0
        if is_frs_low:
            _mem.wideband = 0
        else:
            _mem.wideband = 1 if mem.mode == "FM" else 0

        _mem.pad[0] = 0xFF
        _mem.pad[1] = 0xFF

        for setting in mem.extra:
            if setting.get_name() == "dualwatch":
                val = str(setting.value)
                if val in DUALWATCH_LIST:
                    _mem.dualwatch = DUALWATCH_LIST.index(val)

    def validate_memory(self, mem):
        msgs = super().validate_memory(mem)
        if mem.empty:
            msgs.append(chirp_common.ValidationError(
                "Rocky Talkie 5W GMRS channels are fixed and cannot be empty"
            ))
            return msgs

        if 8 <= mem.number <= 14 and mem.mode != "NFM":
            msgs.append(chirp_common.ValidationError(
                "GMRS channels 8-14 must use NFM (12.5 kHz, 0.5 W)"
            ))
        return msgs

    def get_settings(self):
        _settings = self._memobj.settings
        basic = RadioSettingGroup("basic", "Basic Settings")
        top = RadioSettings(basic)

        rs = RadioSetting(
            "tx_beep",
            "Transmit / Roger Beep",
            RadioSettingValueBoolean(bool(_settings.tx_beep)),
        )
        rs.set_doc("Play a confirmation tone when releasing PTT.")
        basic.append(rs)

        rs = RadioSetting(
            "key_lock",
            "Channel / Key Lock",
            RadioSettingValueBoolean(bool(_settings.key_lock)),
        )
        rs.set_doc("Lock front-panel channel and menu buttons.")
        basic.append(rs)

        rs = RadioSetting(
            "repeater_en",
            "Enable Repeater Channels (15R-22R)",
            RadioSettingValueBoolean(bool(_settings.repeater_en)),
        )
        rs.set_doc(
            "Include GMRS repeater channels 15R-22R in channel rotation."
        )
        basic.append(rs)

        rs = RadioSetting(
            "wx_alert",
            "NOAA Weather Alerts",
            RadioSettingValueBoolean(bool(_settings.wx_alert)),
        )
        rs.set_doc("Monitor NOAA weather alert tones.")
        basic.append(rs)

        vol = int(_settings.volume)
        if vol > 10:
            vol = 10
        rs = RadioSetting(
            "volume",
            "Speaker Volume",
            RadioSettingValueInteger(0, 10, vol),
        )
        rs.set_doc("Speaker audio volume level (0 = muted, 10 = maximum).")
        basic.append(rs)

        raw_ch = int(_settings.active_channel)
        if raw_ch in ACTIVE_CH_VALUES:
            ch_idx = ACTIVE_CH_VALUES.index(raw_ch)
        else:
            ch_idx = 0

        def apply_active_channel(setting, obj):
            name = str(setting.value)
            obj.active_channel = ACTIVE_CH_VALUES[ACTIVE_CH_NAMES.index(name)]

        rs = RadioSetting(
            "active_channel",
            "Active Channel",
            RadioSettingValueList(ACTIVE_CH_NAMES, current_index=ch_idx),
        )
        rs.set_doc(
            "Currently selected active GMRS simplex or repeater channel."
        )
        rs.set_apply_callback(apply_active_channel, _settings)
        basic.append(rs)

        wx_idx = int(_settings.wx_channel)
        if wx_idx >= len(WX_CHANNELS):
            wx_idx = 0

        def apply_wx_channel(setting, obj):
            obj.wx_channel = WX_CHANNELS.index(str(setting.value))

        rs = RadioSetting(
            "wx_channel",
            "NOAA Weather Channel",
            RadioSettingValueList(WX_CHANNELS, current_index=wx_idx),
        )
        rs.set_doc("Selected NOAA weather radio channel (WX 1-11).")
        rs.set_apply_callback(apply_wx_channel, _settings)
        basic.append(rs)

        def apply_auto_shutoff(setting, obj):
            if bool(setting.value):
                # Preserve factory 0xFF if already enabled as 0xFF
                if int(obj.auto_shutoff) == 0x00:
                    obj.auto_shutoff = 0x01
            else:
                obj.auto_shutoff = 0x00

        rs = RadioSetting(
            "auto_shutoff",
            "36-Hour Auto-Shutoff",
            RadioSettingValueBoolean(bool(int(_settings.auto_shutoff))),
        )
        rs.set_doc(
            "Automatically power off the radio after 36 hours of "
            "inactivity to preserve battery."
        )
        rs.set_apply_callback(apply_auto_shutoff, _settings)
        basic.append(rs)

        return top

    def set_settings(self, settings):
        for element in settings:
            if not isinstance(element, RadioSetting):
                self.set_settings(element)
                continue
            if element.has_apply_callback():
                element.run_apply_callback()
            elif element.value.get_mutable():
                setattr(self._memobj.settings, element.get_name(),
                        element.value)

    @classmethod
    def match_model(cls, filedata, filename):
        return (
            len(filedata) == cls._memsize and
            filedata[0x0000:0x0001] == b"T" and
            filedata[0x0018:0x001D] == MODEL_TAG and
            filedata[0x00A0:0x00A1] == b"T"
        )
