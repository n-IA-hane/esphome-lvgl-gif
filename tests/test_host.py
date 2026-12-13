"""End-to-end test: the component inside ESPHome, built for the PC.

Compiles tests/e2e/host_test.yaml, runs it without a window, reads the
checkpoints it logs and compares what LVGL drew with the expected frames.

Run: python tests/test_host.py /path/to/esphome
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import struct
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_roundtrip as rt  # noqa: E402

encoder = rt.encoder
E2E = Path(__file__).resolve().parent / "e2e"
OUT = E2E / "out"
EXAMPLES = E2E.parent.parent / "examples"


def expected_frames(paths, size, ping_pong, duration=None, tolerance=0):
    frames, delays = encoder.load_frames([str(p) for p in paths], size, (0, 0, 0), duration)
    stream = encoder.encode(frames, delays, 256, False, ping_pong, tolerance).data
    shown, entries, forward = rt.reference_play(stream, 1)
    return shown, frames[0].size


def read_snapshot(name):
    raw = (OUT / name).read_bytes()
    width, height = struct.unpack_from("<HH", raw)
    return list(struct.unpack_from(f"<{width * height}H", raw, 4)), (width, height)


def main(esphome: str) -> int:
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("*.raw"):
        old.unlink()
    build = subprocess.run(
        [esphome, "-s", "out_dir", str(OUT), "compile", "host_test.yaml"],
        cwd=E2E,
        capture_output=True,
        text=True,
    )
    if build.returncode != 0:
        print(build.stdout[-3000:], build.stderr[-2000:])
        print("FAIL  build")
        return 1
    program = next((E2E / ".esphome" / "build" / "lvgl-gif-test" / ".pioenvs").glob("*/program"))
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    try:
        log = subprocess.run([str(program)], env=env, capture_output=True, text=True, timeout=9).stdout
    except subprocess.TimeoutExpired as done:
        log = (done.stdout or b"").decode() if isinstance(done.stdout, bytes) else (done.stdout or "")
    log = re.sub(r"\x1b\[[0-9;]*m", "", log)
    steps: dict[str, dict[str, str]] = {}
    ready: list[str] = []
    for line in log.splitlines():
        if "][check:" not in line:
            continue
        fields = dict(part.split("=", 1) for part in line.split("]: ", 1)[1].split())
        if fields["step"] == "ready":
            ready.append(fields["who"])
        else:
            steps[fields["step"]] = fields
    problems = [line for line in log.splitlines() if "[E]" in line or "[W][lvgl_gif" in line]

    failures = 0

    def check(name: str, condition: bool, detail: str = "") -> None:
        nonlocal failures
        if not condition:
            failures += 1
        print(f"{'ok   ' if condition else 'FAIL '} {name}{' (' + detail + ')' if detail and not condition else ''}")

    def num(step: str, key: str) -> float:
        return float(steps.get(step, {}).get(key, "nan"))

    check("ran to the end", "finished" in steps, str(sorted(steps)))
    check("no errors or warnings logged", not problems, "; ".join(problems[:3]))
    check("plays on its own after boot", num("started", "loop_playing") == 1 and num("started", "loop") > 0)
    check("auto_start: false waits on the first frame", num("started", "once") == 0 and num("started", "once_playing") == 0)
    check("pause freezes the frame", num("paused", "loop_playing") == 0 and num("paused", "loop") == num("still_paused", "loop"))
    check("play continues", num("resumed", "loop_playing") == 1 and num("resumed", "loop") != num("paused", "loop"))
    check("stop returns to the first frame", num("stopped", "loop") == 0 and num("stopped", "loop_playing") == 0)
    check("speed 0.25 slows 60 ms frames to 240 ms", num("slow", "loop") == 1 and num("slow", "speed") == 0.25)
    check("a new source resizes the widget", num("switched", "width") == 80)
    check("ping-pong plays the walk back", num("switched", "max_entry") > 23, steps.get("switched", {}).get("max_entry", ""))
    check("once stops on the last frame", num("once_done", "once") == 2 and num("once_done", "once_playing") == 0)
    check("play restarts a finished animation", num("once_again", "once") == 2 and ready.count("once") == 2, str(ready))
    check("repeat_count ends the ping-pong on the first frame", num("pp_done", "pp") == 0 and num("pp_done", "pp_playing") == 0 and ready.count("pp") == 1, str(ready))
    check("a hidden player waits", num("hidden", "hidden") == 0)
    check("it plays once its page is shown", num("shown", "hidden") > 0)
    check("the C++ API works from lambdas", num("lambda", "speed") == 2.0 and num("lambda", "playing") == 0)

    ball, ball_size = expected_frames([EXAMPLES / "demo.gif"], None, False)
    small, small_size = expected_frames([EXAMPLES / "demo.gif"], (80, 80), True, tolerance=8)
    stills, stills_size = expected_frames([E2E / f"still_{i}.png" for i in range(3)], None, False, 40)
    for name, frames, size, index in (
        ("paused.raw", ball, ball_size, int(num("paused", "loop")) if "paused" in steps else 0),
        ("stopped.raw", ball, ball_size, 0),
        ("once.raw", stills, stills_size, 2),
        ("pp.raw", small, small_size, 0),
    ):
        try:
            drawn, drawn_size = read_snapshot(name)
            same = drawn_size == size and drawn == frames[index]
        except (OSError, struct.error) as err:
            same, drawn_size = False, str(err)
        check(f"LVGL drew frame {index} exactly ({name})", same, f"size {drawn_size}, expected {size}")
    print(f"\n{failures} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
