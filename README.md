# lvgl_gif: animated GIFs for ESPHome LVGL

An ESPHome external component that plays animated images on an LVGL display.

ESPHome's LVGL `animimg` widget needs every frame as a separate raw image, so a
20 frame animation at 360x360 takes 5 MB of flash. `lvgl_gif` takes one GIF (or
APNG, animated WebP, or a list of still pictures), converts it at build time
and plays it from a compressed stream. In the measurements below it is 2.5 to
24 times smaller.

- Speed control: plays at the timing stored in the file by default, faster or
  slower on request, changeable while it runs.
- Three modes: `loop` (first to last, then again), `ping_pong` (first to last,
  then back to the first) and `once`.
- Repeat count, rests at either end, play, pause, stop and restart actions, and
  an event when a finite animation ends.
- A normal LVGL widget: styles, alignment, events and `lvgl.*` actions work as
  for any other widget.
- No fork of ESPHome's `lvgl` component. The widget registers itself through
  the public widget registry.

## Status

Tested on a PC against ESPHome 2026.11.3 and 2026.12.0b3 (both use LVGL 9.6.0):
the decoder against an independent reference, damaged data, and the whole
component inside ESPHome with the SDL display. A 360x360 ping-pong animation
also ran on a Waveshare ESP32-S3 Touch LCD 1.85C Box V2 with ESP-IDF 6.1.1.
Set the logger to `VERBOSE` to measure frame decoding on your target.

The player allocates the canvas and shared LZW workspace on first use.
Opaque frames reuse decoded RGB565 runs. Transparent and padded images keep
the general decoder. Restarting on an intact first frame reuses the current
canvas without decoding it again.

For one 20-frame, 360x360 animation the 38-step ping-pong cycle matched
Pillow and LVGL 9.6 pixel for pixel. The stream used 1,618,650 bytes versus
3,109,065 bytes for a conventional GIF with an explicit reverse sequence.
Both renderers needed a 259,200-byte RGB565 canvas. A host benchmark of the
decoder alone measured median times of 0.85 ms per frame for this decoder
and 1.22 ms for LVGL. These timings exclude display transfers and will vary
with the processor, memory and input file.

## Install

```yaml
external_components:
  - source: github://n-IA-hane/esphome-lvgl-gif@dev
    components: [lvgl_gif]
```

## Quick start

Save [demo.gif](examples/demo.gif) next to your YAML file. Add the animation
and widget to your display configuration. For a complete configuration, see
the [SDL example](examples/host.yaml) or the [ESP32-S3 example](examples/esp32-s3-round.yaml).


```yaml
lvgl_gif:
  - id: idle_gif
    file: demo.gif

lvgl:
  pages:
    - id: main_page
      widgets:
        - gif_player:
            id: idle
            src: idle_gif
            align: CENTER
```

## Animations

Each entry under `lvgl_gif:` is one animation stored in flash.

| Option | Default | Meaning |
| --- | --- | --- |
| `id` | required | Name used by `src:` |
| `file` | | A GIF, APNG or animated WebP. A local path or an `https://` address |
| `frames` | | Instead of `file`: a list of still pictures used as the frames |
| `frame_duration` | from the file | Time per frame. Required with `frames` |
| `resize` | source size | `WIDTHxHEIGHT`. The picture is scaled at build time |
| `colors` | `256` | Colors per frame, 2 to 256. Fewer colors make it smaller |
| `tolerance` | `0` | How far a pixel may drift from the source (0 to 64 out of 255) before it is redrawn |
| `dither` | `false` | Dithering hides color steps in gradients but makes the data larger |
| `ping_pong` | `false` | Store the walk back. Only needed when `ping_pong` mode is chosen from a lambda |
| `background_color` | `0x000000` | Color put behind see-through parts of the source |

With `tolerance: 0`, palette reduction and RGB565 conversion still apply.
Try `tolerance: 8` to skip small changes between frames and save flash.
Check the result on your display, especially for subtle gradients.

The walk back for `ping_pong` is stored automatically when a widget or an
`lvgl.gif_player.update` action in the configuration uses that mode with the
animation.

Still frames with a fixed time per frame:

```yaml
lvgl_gif:
  - id: idle_gif
    frames:
      - images/idle_00.png
      - images/idle_01.png
      - images/idle_02.png
    frame_duration: 330ms
    resize: 240x240
    tolerance: 8
```

## The gif_player widget

| Option | Default | Meaning |
| --- | --- | --- |
| `src` | required | The animation to play |
| `speed` | `1.0` | `2.0` is twice as fast, `0.5` half speed. 0.05 to 20, or a lambda |
| `mode` | `loop` | `loop`, `ping_pong` or `once` |
| `repeat_count` | `forever` | Number of cycles to play. One ping-pong cycle is there and back |
| `start_delay` | `0ms` | Rest on the first frame before each new cycle |
| `end_delay` | `0ms` | Rest on the last frame. In `ping_pong` mode this is the far end |
| `auto_start` | `true` | Start playing when the widget is created |
| `play_hidden` | `false` | Keep decoding while the widget is not visible |

All the usual widget options (position, size, alignment, styles, `on_click`
and the other event triggers) apply.

```yaml
- gif_player:
    id: idle
    src: idle_gif
    align: CENTER
    mode: ping_pong
    end_delay: 2s
    repeat_count: 1
    auto_start: false
    on_ready:
      - logger.log: "Idle animation finished"
```

`on_ready` fires when an animation with a `repeat_count`, or in `once` mode,
has played to its end. `once` stops on the last frame; a finished `ping_pong`
rests on the first.

## Actions

```yaml
- lvgl.gif_player.play: idle      # continue, or start again if it had finished
- lvgl.gif_player.pause: idle     # freeze on the current frame
- lvgl.gif_player.stop: idle      # back to the first frame and freeze
- lvgl.gif_player.restart: idle   # play again from the first frame
- lvgl.gif_player.update:
    id: idle
    src: other_gif
    speed: 1.5
    mode: loop
```

`lvgl.gif_player.update` accepts `src`, `speed`, `mode`, `repeat_count`,
`start_delay`, `end_delay`, `play_hidden` and the usual style options. A new
`src` starts from its first frame and keeps the speed, mode and delays.

From a lambda:

```cpp
id(idle)->set_speed(2.0f);
id(idle)->set_mode(lvgl_gif::GIF_MODE_PING_PONG);
id(idle)->restart();
if (id(idle)->is_playing()) { ... }
```

## Size and memory

Flash, measured on four 20 frame animations at 360x360 with 256 colors per
frame. The same frames stored as raw RGB565 images take 5062 kB.

| Picture | Exact | `tolerance: 8` | `tolerance: 8`, ping-pong |
| --- | --- | --- | --- |
| Flat artwork | 401 kB | 210 kB | 345 kB |
| Logo with a glow | 1203 kB | 760 kB | 1076 kB |
| Portrait | 1511 kB | 684 kB | 1122 kB |
| Busy portrait with particles | 2029 kB | 1544 kB | 1986 kB |

GIF compression suits drawings and flat colors far better than photo-like
pictures where every pixel changes on every frame. A ping-pong animation is
larger than a loop of the same frames because the walk back is stored too.

Each player needs one RGB565 canvas of width x height x 2 bytes plus any
row padding. LVGL allocates this canvas. All players share 16 KiB of decode
tables. The actual use of PSRAM depends on your allocator configuration.

The LVGL thread decodes one frame per step. By default, hidden widgets
pause advancement until visible again. Set `play_hidden: true` to keep them running.

## Limits

- The picture is opaque. See-through parts of the source are filled with
  `background_color`.
- At most 256 colors per frame. Use `frames` with the original pictures
  rather than a GIF when the source has more, to avoid reducing colors twice.
- Frame times are stored in milliseconds up to 65.5 seconds. GIF times below
  20 ms are played as 100 ms, as browsers do.

## How it works

The build converts the source into its own stream. It keeps GIF's LZW coding
but lays the frames out for a small decoder that only ever plays forwards:
each frame is either the whole picture or the rectangle that changed, with one
palette entry meaning "leave this pixel". The walk back of a ping-pong is a
second list of frames in the same stream, and whole-picture frames are shared
between the two directions. The decoder paints RGB565 pixels straight into an
LVGL draw buffer that an ordinary LVGL image object shows.

## Tools and tests

`tools/frames_to_gif.py` joins numbered still pictures into one animated GIF:

```sh
python tools/frames_to_gif.py idle.gif --duration 330 idle_*.png
```

The tests use Pillow, a C++ compiler and, for the last one, ESPHome with SDL2.
The end-to-end test uses the local component in this checkout.

```sh
mkdir -p build
g++ -std=gnu++20 -O2 -fsanitize=address,undefined -I components/lvgl_gif \
    tests/decode_tool.cpp components/lvgl_gif/gif_decoder.cpp -o build/decode_tool
python tests/test_roundtrip.py build/decode_tool   # firmware decoder against a reference
python tests/test_sources.py                      # GIF, APNG, WebP and still pictures
python tests/test_host.py "$(which esphome)"      # the component inside ESPHome on a PC
```

`examples/host.yaml` runs on a PC in an SDL window; `examples/esp32-s3-round.yaml`
is a starting point for an ESP32-S3 with a round 240x240 display.
