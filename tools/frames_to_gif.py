#!/usr/bin/env python3
"""Join numbered still images into one animated GIF.

Each frame gets its own palette of up to 256 colors, picked without dithering
so that the parts that do not move stay identical from frame to frame.

    frames_to_gif.py OUT.gif --duration 330 frame_00.png frame_01.png ...
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from PIL import Image, ImageSequence


def build(paths: list[Path], target: Path, duration_ms: int, colors: int) -> None:
    frames = []
    for path in paths:
        with Image.open(path) as source:
            frames.append(
                source.convert("RGB").quantize(
                    colors=colors,
                    method=Image.Quantize.MEDIANCUT,
                    # A few k-means passes keep rare colors from being lost.
                    kmeans=3,
                    dither=Image.Dither.NONE,
                )
            )
    if any(frame.size != frames[0].size for frame in frames):
        sys.exit("all frames must have the same size")
    target.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        target,
        save_all=True,
        append_images=frames[1:],
        duration=duration_ms,
        loop=0,
        optimize=False,
        disposal=1,
    )
    # Read it back: the pictures must come out exactly as they went in, each
    # for the same time. The GIF writer joins identical neighbours into one
    # longer frame, so compare the timelines rather than the frame counts.
    played: list[bytes] = []
    with Image.open(target) as written:
        for frame in ImageSequence.Iterator(written):
            shown_for = frame.info.get("duration", duration_ms)
            if shown_for % duration_ms:
                sys.exit(f"{target}: a frame lasts {shown_for} ms")
            played.extend([frame.convert("RGB").tobytes()] * (shown_for // duration_ms))
    wanted = [frame.convert("RGB").tobytes() for frame in frames]
    if played != wanted:
        sys.exit(f"{target}: does not play back like the source frames")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("target", type=Path)
    parser.add_argument("frames", type=Path, nargs="+")
    parser.add_argument("--duration", type=int, required=True, help="milliseconds per frame")
    parser.add_argument("--colors", type=int, default=256)
    args = parser.parse_args()
    build(sorted(args.frames), args.target, args.duration, args.colors)
    size = args.target.stat().st_size
    print(f"{args.target}: {len(args.frames)} frames, {size // 1024} kB")


if __name__ == "__main__":
    main()
