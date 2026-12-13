"""Round-trip tests for the converter and the firmware decoder.

Each case is converted with encoder.py, painted with the firmware decoder
(built for the PC by the caller, with sanitizers on) and compared pixel by
pixel with an independent reference decoder written here. Where the source
has few colors, the result must also match the source frames exactly.

Run: python tests/test_roundtrip.py /path/to/decode_tool
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "lvgl_gif_encoder", ROOT / "components" / "lvgl_gif" / "encoder.py"
)
encoder = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = encoder
_spec.loader.exec_module(encoder)


def rgb565(image: Image.Image) -> list[int]:
    return [
        ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        for r, g, b in image.convert("RGB").getdata()
    ]


def reference_lzw(data: bytes, min_code: int, count: int) -> list[int]:
    """Textbook GIF LZW decoder, deliberately unlike the firmware one."""
    clear = 1 << min_code
    end = clear + 1
    table: list[tuple[int, ...]] = []

    def reset():
        table.clear()
        table.extend((i,) for i in range(clear))
        table.extend([(), ()])

    reset()
    size = min_code + 1
    out: list[int] = []
    previous: tuple[int, ...] | None = None
    bits = 0
    held = 0
    position = 0
    while len(out) < count:
        while held < size:
            bits |= data[position] << held
            position += 1
            held += 8
        code = bits & ((1 << size) - 1)
        bits >>= size
        held -= size
        if code == clear:
            reset()
            size = min_code + 1
            previous = None
            continue
        if code == end:
            break
        if previous is None:
            entry = table[code]
        elif code < len(table):
            entry = table[code]
            if len(table) < 4096:
                table.append(previous + (entry[0],))
        else:
            assert code == len(table), "corrupt stream"
            entry = previous + (previous[0],)
            table.append(entry)
        if len(table) == (1 << size) and size < 12:
            size += 1
        out.extend(entry)
        previous = entry
    return out[:count]


def reference_play(stream: bytes, cycles: int) -> tuple[list[list[int]], int, int]:
    magic, version, _, width, height, entries, forward = encoder.HEADER.unpack_from(stream)
    assert magic == b"LGIF" and version == 1
    canvas = [0xA5A5] * (width * height)
    shown = []
    for _ in range(cycles):
        for index in range(entries):
            offset, _delay = encoder.TABLE_ENTRY.unpack_from(
                stream, encoder.HEADER.size + encoder.TABLE_ENTRY.size * index
            )
            left, top, w, h, flags, transparent, colors, min_code, length = (
                encoder.FRAME_HEADER.unpack_from(stream, offset)
            )
            if w and h:
                colors += 1
                base = offset + encoder.FRAME_HEADER.size
                palette = struct.unpack_from(f"<{colors}H", stream, base)
                base += colors * 2
                pixels = reference_lzw(stream[base : base + length], min_code, w * h)
                assert len(pixels) == w * h, "frame is short"
                for i, value in enumerate(pixels):
                    if flags & encoder.FLAG_TRANSPARENT and value == transparent:
                        continue
                    canvas[(top + i // w) * width + left + i % w] = palette[value]
            shown.append(list(canvas))
    return shown, entries, forward


def firmware_play(tool: str, stream: bytes, cycles: int, padding: int):
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "stream.bin"
        target = Path(tmp) / "out.raw"
        source.write_bytes(stream)
        result = subprocess.run(
            [tool, str(source), str(cycles), str(target), str(padding)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"decoder failed: {result.stderr.strip()}"
        width, height, forward, total = (int(v) for v in result.stdout.split())
        raw = target.read_bytes()
    per_frame = width * height
    count = len(raw) // (per_frame * 2)
    frames = [
        list(struct.unpack_from(f"<{per_frame}H", raw, i * per_frame * 2))
        for i in range(count)
    ]
    return frames, total, forward


# --- test pictures -----------------------------------------------------------


def moving_box(size=(64, 48), frames=10):
    out = []
    for i in range(frames):
        image = Image.new("RGB", size, (16, 32, 48))
        ImageDraw.Draw(image).rectangle((4 + i * 4, 10, 16 + i * 4, 30), fill=(248, 200, 8))
        out.append(image)
    return out


def static_then_change(size=(40, 40)):
    a = Image.new("RGB", size, (0, 0, 0))
    b = a.copy()
    b.putpixel((39, 39), (248, 252, 248))
    return [a, a.copy(), b, b.copy(), a.copy()]


def noise(size=(97, 61), frames=6, seed=1):
    rng = random.Random(seed)
    out = []
    for _ in range(frames):
        image = Image.new("RGB", size)
        image.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(size[0] * size[1])])
        out.append(image)
    return out


def gradients(size=(120, 90), frames=8):
    out = []
    for f in range(frames):
        image = Image.new("RGB", size)
        image.putdata(
            [
                ((x * 2 + f * 9) % 256, (y * 3 + f * 5) % 256, (x + y + f * 13) % 256)
                for y in range(size[1])
                for x in range(size[0])
            ]
        )
        out.append(image)
    return out


def two_colors(size=(33, 17), frames=4):
    out = []
    for f in range(frames):
        image = Image.new("RGB", size, (0, 0, 0))
        draw = ImageDraw.Draw(image)
        for x in range(f, size[0], 4):
            draw.line((x, 0, x, size[1]), fill=(248, 252, 248))
        out.append(image)
    return out


def slow_fade(size=(48, 32), frames=12):
    """A patch that brightens a little each frame, next to a part that jumps."""
    out = []
    for f in range(frames):
        image = Image.new("RGB", size, (8, 8, 8))
        draw = ImageDraw.Draw(image)
        draw.rectangle((4, 4, 20, 28), fill=(8 + f * 8, 8 + f * 4, 8))
        draw.rectangle((28, 4, 44, 28), fill=(248, 0, 0) if f % 2 else (0, 0, 248))
        out.append(image)
    return out


def exactly_256_colors(size=(32, 32), frames=3):
    out = []
    for f in range(frames):
        image = Image.new("RGB", size)
        image.putdata([(((i + f) % 256) & 0xF8, (((i * 7) % 256) & 0xFC), ((i % 256) & 0xF8)) for i in range(size[0] * size[1])])
        out.append(image)
    return out


CASES = [
    # name, frames, colors, dither, exact (source has few enough colors)
    ("moving box", moving_box(), 256, False, True),
    ("static then change", static_then_change(), 256, False, True),
    ("single frame", moving_box(frames=1), 256, False, True),
    # Repeated next-slot LZW codes overlap by one pixel across many rows.
    ("long opaque run", [Image.new("RGB", (360, 360), (248, 4, 8))], 2, False, True),
    ("two colors", two_colors(), 256, False, True),
    ("two colors, palette of 2", two_colors(), 2, False, True),
    ("noise", noise(), 256, False, False),
    ("noise, 16 colors", noise(seed=2), 16, False, False),
    ("gradients", gradients(), 256, False, False),
    ("gradients, dithered", gradients(), 64, True, False),
    ("256 distinct colors", exactly_256_colors(), 256, False, False),
    ("one pixel wide", [im.resize((1, 37)) for im in moving_box(frames=3)], 256, False, True),
    ("one pixel high", [im.resize((53, 1)) for im in moving_box(frames=3)], 256, False, True),
    ("slow fade", slow_fade(), 256, False, True),
]


def worst_error(shown: list[int], frame: Image.Image) -> int:
    worst = 0
    for value, (r, g, b) in zip(shown, frame.convert("RGB").getdata()):
        worst = max(
            worst,
            abs((((value >> 11) & 31) << 3) - r),
            abs((((value >> 5) & 63) << 2) - g),
            abs(((value & 31) << 3) - b),
        )
    return worst


def main(tool: str) -> int:
    failures = 0
    checked = 0
    for name, source, colors, dither, exact in CASES:
        frames = [encoder._to_display_colors(image) for image in source]
        delays = [100] * len(frames)
        for ping_pong, tolerance in ((False, 0), (True, 0), (False, 12), (True, 12)):
            label = f"{name}{' (ping-pong)' if ping_pong else ''}{f' (tolerance {tolerance})' if tolerance else ''}"
            try:
                animation = encoder.encode(frames, delays, colors, dither, ping_pong, tolerance)
                assert encoder.describe(animation.data).entries == animation.entries
                expected, entries, forward = reference_play(animation.data, 2)
                for padding in (0, 6):
                    got, total, got_forward = firmware_play(tool, animation.data, 2, padding)
                    assert (total, got_forward) == (entries, forward), "frame counts differ"
                    assert len(got) == len(expected), "number of painted frames differs"
                    for index, (a, b) in enumerate(zip(got, expected)):
                        assert a == b, f"entry {index % entries} differs from the reference"
                # The order of play: forwards, then back to the second frame.
                order = list(range(len(frames)))
                if ping_pong:
                    order += list(range(len(frames) - 2, 0, -1))
                assert entries == len(order), f"{entries} entries, expected {len(order)}"
                if exact:
                    # With few colors nothing is rounded, so the panel may only
                    # differ from the source by the tolerance that was asked for.
                    for index, frame_index in enumerate(order * 2):
                        error = worst_error(expected[index], frames[frame_index])
                        assert error <= tolerance, (
                            f"entry {index % entries} is off by {error} from source frame {frame_index}"
                        )
                checked += 1
                print(f"ok    {label}: {animation.entries} entries, {animation.key_frames} key, {len(animation.data)} bytes")
            except AssertionError as err:
                failures += 1
                print(f"FAIL  {label}: {err}")
    # Damaged data must be refused, never read out of bounds (the sanitizers watch).
    animation = encoder.encode([encoder._to_display_colors(i) for i in gradients()], [100] * 8, 256, False, True)
    rng = random.Random(7)
    survived = 0
    for trial in range(400):
        data = bytearray(animation.data)
        if trial % 2:
            del data[rng.randrange(8, len(data)) :]
        for _ in range(rng.randrange(1, 6)):
            if data:
                data[rng.randrange(len(data))] = rng.randrange(256)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.bin"
            path.write_bytes(bytes(data))
            result = subprocess.run([tool, str(path), "1", str(Path(tmp) / "o.raw")], capture_output=True, text=True)
        if "Sanitizer" in result.stderr or result.returncode not in (0, 3, 4):
            failures += 1
            print(f"FAIL  damaged data trial {trial}: {result.stderr.strip()[:200]}")
            break
        survived += 1
    print(f"ok    damaged data: {survived} corrupted streams refused or painted without a memory error")
    print(f"\n{checked} round trips checked, {failures} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
