"""Source loading: what the converter makes of real-world animated images.

Run: python tests/test_sources.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile

from PIL import Image, ImageDraw, features

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("lvgl_gif_encoder", ROOT / "components" / "lvgl_gif" / "encoder.py")
encoder = importlib.util.module_from_spec(spec)
sys.modules["lvgl_gif_encoder"] = encoder
spec.loader.exec_module(encoder)

RED = (248, 0, 0)
GREEN = (0, 252, 0)
BLUE = (0, 0, 248)
WHITE = (248, 252, 248)
BLACK = (0, 0, 0)


def squares(mode: str, count: int = 4) -> list[Image.Image]:
    """A white square stepping right over a see-through (or blue) background."""
    out = []
    for i in range(count):
        image = Image.new(mode, (40, 20), (0, 0, 0, 0) if mode == "RGBA" else BLUE)
        ImageDraw.Draw(image).rectangle((i * 8, 4, i * 8 + 7, 11), fill=(255, 255, 255, 255) if mode == "RGBA" else (255, 255, 255))
        out.append(image)
    return out


def expect_squares(frames, background) -> None:
    assert len(frames) == 4, f"{len(frames)} frames"
    for i, frame in enumerate(frames):
        assert frame.size == (40, 20)
        for x in range(40):
            wanted = WHITE if i * 8 <= x <= i * 8 + 7 else background
            assert frame.getpixel((x, 8)) == wanted, f"frame {i}, x {x}: {frame.getpixel((x, 8))}, wanted {wanted}"
        # Nothing of an earlier frame may be left behind.
        assert frame.getpixel((39 if i < 4 else 0, 18)) == background


def main() -> int:
    failures = 0
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)

        def case(name: str, run) -> None:
            nonlocal failures
            try:
                run()
            except Exception as err:  # noqa: BLE001 - report every kind of failure
                failures += 1
                print(f"FAIL  {name}: {type(err).__name__}: {err}")
            else:
                print(f"ok    {name}")

        def transparent_gif() -> None:
            # Each frame clears the previous one (disposal 2) and is see-through.
            frames = squares("RGBA")
            frames[0].save(tmp / "clear.gif", save_all=True, append_images=frames[1:], duration=[50, 70, 90, 110], loop=0, disposal=2)
            loaded, delays = encoder.load_frames([str(tmp / "clear.gif")], None, (255, 0, 0), None)
            expect_squares(loaded, RED)
            assert delays == [50, 70, 90, 110], delays

        def stacked_gif() -> None:
            # Frames that only store what changed must be laid over the ones before.
            base = Image.new("RGB", (40, 20), BLUE)
            frames = [base.copy()]
            for i in range(1, 4):
                nxt = frames[-1].copy()
                ImageDraw.Draw(nxt).rectangle((i * 8, 4, i * 8 + 7, 11), fill=(255, 255, 255))
                frames.append(nxt)
            frames[0].save(tmp / "stack.gif", save_all=True, append_images=frames[1:], duration=60, loop=0, optimize=True)
            loaded, _ = encoder.load_frames([str(tmp / "stack.gif")], None, (0, 0, 0), None)
            assert len(loaded) == 4
            for i, frame in enumerate(loaded):
                for k in range(1, 4):
                    wanted = WHITE if k <= i else BLUE
                    assert frame.getpixel((k * 8 + 3, 8)) == wanted, f"frame {i}, square {k}"

        def apng() -> None:
            frames = squares("RGBA")
            frames[0].save(tmp / "anim.png", save_all=True, append_images=frames[1:], duration=80, loop=0, disposal=1, blend=0)
            loaded, delays = encoder.load_frames([str(tmp / "anim.png")], None, (0, 255, 0), None)
            expect_squares(loaded, GREEN)
            assert delays == [80] * 4, delays

        def webp() -> None:
            frames = squares("RGB")
            frames[0].save(tmp / "anim.webp", save_all=True, append_images=frames[1:], duration=120, loop=0, lossless=True)
            loaded, delays = encoder.load_frames([str(tmp / "anim.webp")], None, (0, 0, 0), None)
            expect_squares(loaded, BLUE)
            assert delays == [120] * 4, delays

        def stills() -> None:
            paths = []
            for i, frame in enumerate(squares("RGB")):
                frame.save(tmp / f"still_{i}.png")
                paths.append(str(tmp / f"still_{i}.png"))
            loaded, delays = encoder.load_frames(paths, None, (0, 0, 0), 330)
            expect_squares(loaded, BLUE)
            assert delays == [330] * 4, delays

        def fast_gif_delays() -> None:
            # 0 and 10 ms mean "unspecified" in practice; browsers play them at 100 ms.
            frames = squares("RGB")
            frames[0].save(tmp / "fast.gif", save_all=True, append_images=frames[1:], duration=[0, 10, 20, 30], loop=0)
            _, delays = encoder.load_frames([str(tmp / "fast.gif")], None, (0, 0, 0), None)
            assert delays == [100, 100, 20, 30], delays
            _, forced = encoder.load_frames([str(tmp / "fast.gif")], None, (0, 0, 0), 40)
            assert forced == [40] * 4, forced

        def resize() -> None:
            frames = squares("RGB")
            frames[0].save(tmp / "size.gif", save_all=True, append_images=frames[1:], duration=50, loop=0)
            loaded, _ = encoder.load_frames([str(tmp / "size.gif")], (80, 40), (0, 0, 0), None)
            assert all(frame.size == (80, 40) for frame in loaded)
            assert loaded[1].getpixel((23, 15)) == WHITE and loaded[1].getpixel((70, 30)) == BLUE

        def mixed_sizes() -> None:
            Image.new("RGB", (8, 8), BLUE).save(tmp / "a.png")
            Image.new("RGB", (9, 8), BLUE).save(tmp / "b.png")
            try:
                encoder.load_frames([str(tmp / "a.png"), str(tmp / "b.png")], None, (0, 0, 0), 100)
            except ValueError as err:
                assert "same size" in str(err)
            else:
                raise AssertionError("frames of different sizes were accepted")
            loaded, _ = encoder.load_frames([str(tmp / "a.png"), str(tmp / "b.png")], (8, 8), (0, 0, 0), 100)
            assert len(loaded) == 2

        def single_picture() -> None:
            Image.new("RGB", (8, 8), BLUE).save(tmp / "one.png")
            loaded, delays = encoder.load_frames([str(tmp / "one.png")], None, (0, 0, 0), None)
            animation = encoder.encode(loaded, delays)
            assert (animation.frames, animation.entries, animation.key_frames) == (1, 1, 1)

        def long_delay() -> None:
            # The stream stores 16-bit delays; longer ones are held at the maximum.
            frames = squares("RGB", 2)
            frames[0].save(tmp / "long.gif", save_all=True, append_images=frames[1:], duration=[90000, 50], loop=0)
            _, delays = encoder.load_frames([str(tmp / "long.gif")], None, (0, 0, 0), None)
            assert delays == [65535, 50], delays

        case("GIF with transparency, each frame clearing the last", transparent_gif)
        case("GIF storing only what changed", stacked_gif)
        case("APNG", apng)
        if features.check("webp"):
            case("animated WebP", webp)
        else:
            print("skip  animated WebP (this Pillow has no WebP support)")
        case("list of still pictures", stills)
        case("very short GIF delays and frame_duration", fast_gif_delays)
        case("resize", resize)
        case("frames of different sizes", mixed_sizes)
        case("one still picture", single_picture)
        case("delay longer than the stream can store", long_delay)
    print(f"\n{failures} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
