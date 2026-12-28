"""Music modes that react to the light's built-in microphone.

The commands are the Govee app's own for the H6076, captured by
scroom/ha-govee-local-segments. The meaning of their bytes comes from the
protocol notes in teh-hippo/ha-govee-led-ble.
"""

from typing import NamedTuple


class MusicEffect(NamedTuple):
    """A music mode's code and the bytes that configure it.

    ``params`` follow the sensitivity in the frame that starts the mode: a
    fixed-color flag and, when it is 1, the RGB color. Rhythm has one more
    byte before the flag, 1 for dynamic or 0 for calm. Frames are padded with
    zeros, so a flag of 0 is left out.

    Modes with a ``palette`` have no ``params``. The palette is sent ahead of
    that frame: the number of colors, the colors, then any parameters of the
    mode.
    """

    code: int
    params: bytes = b""
    palette: bytes = b""


# Every mode with a palette sends this one. It is a deliberate fixed default,
# the seven colors in scroom's capture of the app: red, orange, yellow, green,
# blue, cyan and violet.
_PALETTE = bytes.fromhex("07 ff0000 ff7f00 ffff00 00ff00 0000ff 00ffff 8b00ff")

# The music_ prefix keeps the names apart from scenes, some of which are also
# called energetic, torch, shiny or candy_crush.
MUSIC_EFFECTS: dict[str, MusicEffect] = {
    "music_energetic": MusicEffect(0x00, b"\x01\xff\x00\x00"),  # fixed color: red
    "music_rhythm": MusicEffect(0x04, b"\x01"),  # dynamic
    "music_bounce": MusicEffect(0x08),
    "music_hopping": MusicEffect(0x02),
    "music_beat": MusicEffect(0x06),
    "music_spray": MusicEffect(0x07),
    "music_skittles": MusicEffect(0x4D, palette=_PALETTE),
    "music_torch": MusicEffect(0x50, palette=_PALETTE),
    "music_candy_crush": MusicEffect(0x4E, palette=_PALETTE),
    "music_fusion": MusicEffect(0x4F, palette=_PALETTE),
    "music_shiny": MusicEffect(0x51, palette=_PALETTE),
    # The three extra bytes are likely start point, gradient and speed (97).
    "music_separation": MusicEffect(0x32, palette=_PALETTE + b"\x02\x00\x61"),
}
