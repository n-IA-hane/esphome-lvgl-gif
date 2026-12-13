"""Build-time converter from an animated image to the lvgl_gif play stream.

The stream keeps GIF's LZW coding, so it stays as small as a GIF, but it is
laid out for a small decoder that only ever plays forwards:

* every frame is either a key frame (the whole picture) or a delta frame
  (the changed rectangle, with one palette entry meaning "leave the pixel");
* frames are listed in play order, so a ping-pong animation simply carries a
  second list of frames that walks back from the last frame to the second;
* key frames are shared between the two lists, so walking back costs no flash
  for pictures that change everywhere, and little for the rest.

This module has no ESPHome imports so it can be tested on its own.
"""

from __future__ import annotations

from dataclasses import dataclass
import io
import struct

from PIL import Image, ImageChops, ImageSequence

MAGIC = b"LGIF"
VERSION = 1
FLAG_KEY = 0x01
FLAG_TRANSPARENT = 0x02
# GIF players treat very short delays as "unspecified"; follow the browsers.
MIN_DELAY_MS = 20
DEFAULT_DELAY_MS = 100
KMEANS_PASSES = 3
HEADER = struct.Struct("<4sBBHHHH")
TABLE_ENTRY = struct.Struct("<IH")
FRAME_HEADER = struct.Struct("<HHHHBBBBI")
# A delta that changes nothing: no rectangle, no data.
EMPTY_FRAME = FRAME_HEADER.pack(0, 0, 0, 0, 0x02, 0, 0, 2, 0)

_RB_LUT = [v & 0xF8 for v in range(256)]
_G_LUT = [v & 0xFC for v in range(256)]


@dataclass
class Animation:
    data: bytes
    width: int
    height: int
    frames: int  # frames in the forward pass
    entries: int  # frames in play order, including the walk back
    key_frames: int
    duration_ms: int


def _to_display_colors(image: Image.Image) -> Image.Image:
    """Drop the bits an RGB565 panel cannot show, so equal pixels compare equal."""
    return image.convert("RGB").point(_RB_LUT + _G_LUT + _RB_LUT)


def _flatten(image: Image.Image, background: tuple[int, int, int]) -> Image.Image:
    rgba = image.convert("RGBA")
    base = Image.new("RGBA", rgba.size, background + (255,))
    base.alpha_composite(rgba)
    return base.convert("RGB")


def load_frames(
    paths: list[str],
    size: tuple[int, int] | None,
    background: tuple[int, int, int],
    frame_duration_ms: int | None,
) -> tuple[list[Image.Image], list[int]]:
    """Return fully composed RGB frames and their delays in milliseconds."""
    frames: list[Image.Image] = []
    delays: list[int] = []
    for path in paths:
        with Image.open(path) as source:
            for frame in ImageSequence.Iterator(source):
                # WebP only knows how long a frame lasts once it is decoded.
                frame.load()
                delay = frame.info.get("duration", 0)
                if frame_duration_ms is not None:
                    delay = frame_duration_ms
                elif delay < MIN_DELAY_MS:
                    delay = DEFAULT_DELAY_MS
                picture = _flatten(frame, background)
                if size is not None and picture.size != size:
                    picture = picture.resize(size, Image.Resampling.LANCZOS)
                frames.append(_to_display_colors(picture))
                delays.append(min(int(delay), 0xFFFF))
    if not frames:
        raise ValueError("no frames found")
    first = frames[0].size
    if any(frame.size != first for frame in frames):
        raise ValueError("all frames must have the same size; set resize")
    return frames, delays


def _quantize(image: Image.Image, colors: int, dither: bool) -> Image.Image:
    """Return a palette image with at most `colors` entries, exact when possible."""
    found = image.getcolors(maxcolors=colors)
    if found is not None:
        # Few enough colors: build the palette by hand so nothing is approximated.
        palette = Image.new("P", (1, 1))
        flat: list[int] = []
        for _, rgb in found:
            flat.extend(rgb)
        palette.putpalette(flat + [0] * (768 - len(flat)))
        return image.quantize(palette=palette, dither=Image.Dither.NONE)
    # Median cut alone gives rare colors (a red streak in a blue picture) to
    # their nearest common neighbour; a few k-means passes pull the palette back.
    reduced = image.quantize(
        colors=colors,
        method=Image.Quantize.MEDIANCUT,
        kmeans=KMEANS_PASSES,
        dither=Image.Dither.NONE,
    )
    if not dither:
        return reduced
    return image.quantize(palette=reduced, dither=Image.Dither.FLOYDSTEINBERG)


def _palette_565(image: Image.Image, count: int) -> list[int]:
    raw = image.getpalette()[: count * 3]
    raw += [0] * (count * 3 - len(raw))
    return [
        ((raw[i] & 0xF8) << 8) | ((raw[i + 1] & 0xFC) << 3) | (raw[i + 2] >> 3)
        for i in range(0, count * 3, 3)
    ]


def _lzw(image: Image.Image) -> tuple[int, bytes]:
    """Let Pillow run GIF's LZW coder and return (min code size, joined data)."""
    buffer = io.BytesIO()
    image.save(buffer, format="GIF", optimize=False, interlace=False)
    gif = buffer.getvalue()
    pos = 13
    if gif[10] & 0x80:
        pos += 3 << ((gif[10] & 7) + 1)
    while gif[pos] != 0x2C:
        if gif[pos] != 0x21:
            raise ValueError("unexpected block in encoder output")
        pos += 2
        while gif[pos]:
            pos += gif[pos] + 1
        pos += 1
    if gif[pos + 9] & 0x40:
        raise ValueError("encoder produced an interlaced frame")
    if gif[pos + 9] & 0x80:
        pos += 3 << ((gif[pos + 9] & 7) + 1)
    pos += 10
    min_code = gif[pos]
    pos += 1
    chunks = []
    while gif[pos]:
        chunks.append(gif[pos + 1 : pos + 1 + gif[pos]])
        pos += gif[pos] + 1
    return min_code, b"".join(chunks)


def _differs(a: Image.Image, b: Image.Image, tolerance: int) -> Image.Image:
    """Mask of the pixels where any channel differs by more than `tolerance`."""
    bands = ImageChops.difference(a, b).split()
    worst = ImageChops.lighter(ImageChops.lighter(bands[0], bands[1]), bands[2])
    return worst.point([255 if value > tolerance else 0 for value in range(256)])


def _frame_blob(
    indexed: Image.Image,
    box: tuple[int, int, int, int],
    flags: int,
    transparent: int,
    count: int,
) -> bytes:
    min_code, data = _lzw(indexed)
    left, top, right, bottom = box
    return (
        FRAME_HEADER.pack(
            left,
            top,
            right - left,
            bottom - top,
            flags,
            transparent,
            count - 1,
            min_code,
            len(data),
        )
        + struct.pack(f"<{count}H", *_palette_565(indexed, count))
        + data
    )


def _encode_key(
    picture: Image.Image, colors: int, dither: bool
) -> tuple[bytes, Image.Image]:
    """Encode the whole picture. Returns the frame and what the panel then shows."""
    indexed = _quantize(picture, colors, dither)
    count = max(indexed.getextrema()[1] + 1, 2)
    blob = _frame_blob(indexed, (0, 0) + picture.size, FLAG_KEY, 0, count)
    return blob, _to_display_colors(indexed.convert("RGB"))


def _encode_delta(
    picture: Image.Image,
    previous: Image.Image,
    shown: Image.Image,
    colors: int,
    dither: bool,
    tolerance: int,
) -> tuple[bytes, Image.Image]:
    """Encode only what has to be redrawn to turn `shown` into `picture`.

    A pixel is left alone when the scene did not change there since the
    `previous` source frame, or when what the panel shows is already within
    `tolerance` of what it should be. Either way the error on screen never
    exceeds the larger of the tolerance and the palette rounding.
    """
    redraw = ImageChops.darker(
        _differs(picture, previous, 0), _differs(picture, shown, tolerance)
    )
    box = redraw.getbbox()
    if box is None:
        return EMPTY_FRAME, shown
    mask = redraw.crop(box)
    crop = picture.crop(box)
    # Pixels that stay must not take palette entries from those that change, so
    # paint them with a color that is needed anyway: the first changed pixel's.
    first = mask.crop((0, 0, mask.width, 1)).tobytes().index(255)
    filler = Image.new("RGB", crop.size, crop.getpixel((first, 0)))
    indexed = _quantize(Image.composite(crop, filler, mask), min(colors, 255), dither)
    after = shown.copy()
    after.paste(_to_display_colors(indexed.convert("RGB")), box[:2], mask)
    transparent = indexed.getextrema()[1] + 1
    indexed.paste(transparent, mask=ImageChops.invert(mask))
    blob = _frame_blob(indexed, box, FLAG_TRANSPARENT, transparent, transparent + 1)
    return blob, after


def _is_key(blob: bytes) -> bool:
    return bool(blob[8] & FLAG_KEY)


def encode(
    frames: list[Image.Image],
    delays: list[int],
    colors: int = 256,
    dither: bool = False,
    ping_pong: bool = False,
    tolerance: int = 0,
) -> Animation:
    """Convert display-color frames (see load_frames) into a play stream."""
    width, height = frames[0].size
    count = len(frames)
    keys: dict[int, tuple[bytes, Image.Image]] = {}

    def key(index: int) -> tuple[bytes, Image.Image]:
        if index not in keys:
            keys[index] = _encode_key(frames[index], colors, dither)
        return keys[index]

    def pick(index: int, previous: int, shown: Image.Image, key_worth: int):
        """Cheapest way to show frame `index` right after frame `previous`."""
        as_key = key(index)
        as_delta = _encode_delta(
            frames[index], frames[previous], shown, colors, dither, tolerance
        )
        return as_key if len(as_key[0]) <= len(as_delta[0]) * key_worth else as_delta

    # The stream is written in play order while tracking what the panel shows,
    # so every delta is computed against the picture it will really be drawn on.
    blob, shown = key(0)
    play: list[tuple[bytes, int]] = [(blob, delays[0])]
    for index in range(1, count):
        # In a ping-pong the inner frames are shown twice. A key frame is stored
        # once and serves both directions, so it may cost as much as two deltas.
        twice = ping_pong and index < count - 1
        blob, shown = pick(index, index - 1, shown, 2 if twice else 1)
        play.append((blob, delays[index]))
    if ping_pong:
        # Walk back from the one before last to the second frame; wrapping to
        # the first frame then closes the cycle.
        forward_keys = {index for index in range(count) if _is_key(play[index][0])}
        for index in range(count - 2, 0, -1):
            if index in forward_keys:
                blob, shown = key(index)
            else:
                blob, shown = pick(index, index + 1, shown, 1)
            play.append((blob, delays[index]))

    table_size = HEADER.size + TABLE_ENTRY.size * len(play)
    offsets: dict[int, int] = {}
    body = bytearray()
    table = bytearray()
    for blob, delay in play:
        # A frame used in both directions is stored once and referenced twice.
        ident = id(blob)
        if ident not in offsets:
            offsets[ident] = table_size + len(body)
            body += blob
        table += TABLE_ENTRY.pack(offsets[ident], delay)
    header = HEADER.pack(MAGIC, VERSION, 0, width, height, len(play), count)
    return Animation(
        data=bytes(header + table + body),
        width=width,
        height=height,
        frames=count,
        entries=len(play),
        key_frames=sum(1 for blob, _ in play if _is_key(blob)),
        duration_ms=sum(delays),
    )


def describe(data: bytes) -> Animation | None:
    """Summarize an already converted stream; None when it is not one."""
    if len(data) < HEADER.size:
        return None
    magic, version, _, width, height, entries, frames = HEADER.unpack_from(data)
    if magic != MAGIC or version != VERSION:
        return None
    if len(data) < HEADER.size + TABLE_ENTRY.size * entries:
        return None
    duration = 0
    key_frames = 0
    for index in range(entries):
        offset, delay = TABLE_ENTRY.unpack_from(
            data, HEADER.size + TABLE_ENTRY.size * index
        )
        if offset + FRAME_HEADER.size > len(data):
            return None
        if index < frames:
            duration += delay
        if data[offset + 8] & FLAG_KEY:
            key_frames += 1
    return Animation(
        data=data,
        width=width,
        height=height,
        frames=frames,
        entries=entries,
        key_frames=key_frames,
        duration_ms=duration,
    )
