# From https://github.com/n-IA-hane/esphome-lvgl-gif
# If my work has helped you, please consider a donation.
# Your support helps me maintain this project and build new ones.
# https://github.com/sponsors/n-IA-hane

"""Animated GIFs (and other animated images) for LVGL.

Top level ``lvgl_gif:`` entries convert an animated image at build time into a
compact stream stored in flash. The ``gif_player`` LVGL widget plays it with a
speed control and loop, ping-pong or play-once modes.

The widget is added to ESPHome's LVGL component through its public widget
registry, so no fork of the ``lvgl`` component is needed.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from esphome import automation, external_files
import esphome.codegen as cg
from esphome.components.lvgl.automation import action_to_code
from esphome.components.lvgl.defines import (
    CONF_AUTO_START,
    CONF_MAIN,
    CONF_REPEAT_COUNT,
    CONF_SRC,
    LValidator,
)
from esphome.components.lvgl.lv_validation import lv_milliseconds
from esphome.components.lvgl.lvcode import lv_add
from esphome.components.lvgl.types import LvCompound, LvType
from esphome.components.lvgl.widgets import Widget, WidgetType, get_widgets
from esphome.components.lvgl.widgets.img import CONF_IMAGE
import esphome.config_validation as cv
from esphome.const import (
    CONF_BACKGROUND_COLOR,
    CONF_COLORS,
    CONF_FILE,
    CONF_ID,
    CONF_MODE,
    CONF_RAW_DATA_ID,
    CONF_RESIZE,
    CONF_SPEED,
)
from esphome.core import CORE, HexInt

from . import encoder

try:
    # ESPHome up to 2026.11: LVGL builds its actions with its own class.
    from esphome.components.lvgl.types import ObjUpdateAction as WidgetAction
except ImportError:
    # ESPHome 2026.12 moved them to the core one.
    WidgetAction = automation.ApplyAction

_LOGGER = logging.getLogger(__name__)

DOMAIN = "lvgl_gif"
CODEOWNERS = ["@n-IA-hane"]
DEPENDENCIES = ["lvgl"]
MULTI_CONF = True

CONF_DARK_CLEANUP = "dark_cleanup"
CONF_DITHER = "dither"
CONF_END_DELAY = "end_delay"
CONF_FPS = "fps"
CONF_FRAME_DURATION = "frame_duration"
CONF_FRAMES = "frames"
CONF_GIF_PLAYER = "gif_player"
CONF_PING_PONG = "ping_pong"
CONF_PLAY_HIDDEN = "play_hidden"
CONF_START_DELAY = "start_delay"
CONF_TOLERANCE = "tolerance"

MODE_PING_PONG = "ping_pong"

lvgl_gif_ns = cg.esphome_ns.namespace("lvgl_gif")
GifAnimation = lvgl_gif_ns.class_("GifAnimation")
GifMode = lvgl_gif_ns.enum("GifMode")
MODES = {
    "loop": GifMode.GIF_MODE_LOOP,
    MODE_PING_PONG: GifMode.GIF_MODE_PING_PONG,
    "once": GifMode.GIF_MODE_ONCE,
}


# ---------------------------------------------------------------------------
# Animations: top level `lvgl_gif:` entries
# ---------------------------------------------------------------------------


def _source_file(value) -> Path:
    """A local path, or an http(s) URL that is downloaded into the build cache."""
    value = cv.string_strict(value)
    if value.startswith(("http://", "https://")):
        path = external_files.compute_local_file_path(DOMAIN, value)
        external_files.download_content(value, path, return_content=False)
        return path
    return cv.file_(value)


def _check_source(config):
    if CONF_FRAMES in config and CONF_FRAME_DURATION not in config:
        raise cv.Invalid(
            "frame_duration is required with frames, because still images carry no timing"
        )
    return config


def _fps(value):
    if isinstance(value, bool):
        raise cv.Invalid("fps must be an integer from 1 to 60")
    return cv.int_range(min=1, max=60)(value)


CONFIG_SCHEMA = cv.All(
    cv.Schema(
        {
            cv.Required(CONF_ID): cv.declare_id(GifAnimation),
            # One animated image: GIF, APNG or animated WebP.
            cv.Exclusive(CONF_FILE, "source"): _source_file,
            # Or a list of still images used as the frames.
            cv.Exclusive(CONF_FRAMES, "source"): cv.All(
                cv.ensure_list(_source_file), cv.Length(min=1)
            ),
            cv.Optional(CONF_FRAME_DURATION): cv.positive_time_period_milliseconds,
            # Downsample in source time after applying any frame_duration override.
            cv.Optional(CONF_FPS): _fps,
            cv.Optional(CONF_RESIZE): cv.dimensions,
            cv.Optional(CONF_COLORS, default=256): cv.int_range(min=2, max=256),
            cv.Optional(CONF_DITHER, default=False): cv.boolean,
            cv.Optional(CONF_DARK_CLEANUP, default=False): cv.boolean,
            # How far a pixel may be from the source (0-255 per channel) before
            # it is redrawn. 0 is exact; 8 is invisible on most pictures and
            # makes photo-like animations much smaller.
            cv.Optional(CONF_TOLERANCE, default=0): cv.int_range(min=0, max=64),
            cv.Optional(CONF_PING_PONG, default=False): cv.boolean,
            cv.Optional(CONF_BACKGROUND_COLOR, default=0): cv.hex_int_range(
                min=0, max=0xFFFFFF
            ),
            cv.GenerateID(CONF_RAW_DATA_ID): cv.declare_id(cg.uint8),
        }
    ),
    cv.has_exactly_one_key(CONF_FILE, CONF_FRAMES),
    _check_source,
)


def _played_as_ping_pong(node, animation_id: str) -> bool:
    """Whether any widget or update action plays this animation back and forth.

    Widgets and update actions keep their options under a key named after the
    widget, wherever they sit in the configuration, so a plain walk finds them.
    """
    if isinstance(node, dict):
        for key, value in node.items():
            if (
                key in (CONF_GIF_PLAYER, f"lvgl.{CONF_GIF_PLAYER}.update")
                and isinstance(value, dict)
                and value.get(CONF_MODE) == MODE_PING_PONG
                and str(value.get(CONF_SRC)) == animation_id
            ):
                return True
            if _played_as_ping_pong(value, animation_id):
                return True
    elif isinstance(node, list):
        return any(_played_as_ping_pong(item, animation_id) for item in node)
    return False


def _convert(config, ping_pong: bool) -> encoder.Animation:
    paths = [config[CONF_FILE]] if CONF_FILE in config else config[CONF_FRAMES]
    duration = config.get(CONF_FRAME_DURATION)
    duration_ms = None if duration is None else duration.total_milliseconds
    fps = config.get(CONF_FPS)
    resize = config.get(CONF_RESIZE)
    color = config[CONF_BACKGROUND_COLOR]
    background = ((color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF)
    options = (
        encoder.VERSION,
        resize,
        config[CONF_COLORS],
        config[CONF_DITHER],
        config[CONF_TOLERANCE],
        ping_pong,
        background,
        duration_ms,
    )
    if config[CONF_DARK_CLEANUP]:
        options += ("dark-cleanup-v2",)
    if fps is not None:
        options += ("fps-v1", fps)
    # Converting takes a few seconds for a large animation; the result only
    # depends on the source bytes and these options, so it is kept between builds.
    digest = hashlib.sha256(repr(options).encode())
    for path in paths:
        digest.update(hashlib.sha256(Path(path).read_bytes()).digest())
    cache = Path(CORE.data_dir) / DOMAIN / "converted" / f"{digest.hexdigest()[:24]}.bin"
    if cache.is_file():
        cached = encoder.describe(cache.read_bytes())
        if cached is not None:
            return cached
    try:
        frames, delays = encoder.load_frames(
            [str(path) for path in paths], resize, background, duration_ms, fps=fps
        )
        animation = encoder.encode(
            frames,
            delays,
            config[CONF_COLORS],
            config[CONF_DITHER],
            ping_pong,
            config[CONF_TOLERANCE],
            dark_cleanup=config[CONF_DARK_CLEANUP],
        )
    except (OSError, ValueError) as err:
        raise cv.Invalid(f"Could not convert animation '{config[CONF_ID]}': {err}")
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(animation.data)
    return animation


async def to_code(config):
    animation_id = str(config[CONF_ID])
    ping_pong = config[CONF_PING_PONG] or _played_as_ping_pong(CORE.config, animation_id)
    animation = _convert(config, ping_pong)
    _LOGGER.info(
        "%s: %dx%d, %d frames%s, %.1f s, %d kB in flash (%d kB as raw RGB565 frames)",
        animation_id,
        animation.width,
        animation.height,
        animation.frames,
        " + walk back" if animation.entries > animation.frames else "",
        animation.duration_ms / 1000,
        (len(animation.data) + 1023) // 1024,
        (animation.width * animation.height * 2 * animation.frames + 1023) // 1024,
    )
    data = cg.progmem_array(
        config[CONF_RAW_DATA_ID], [HexInt(byte) for byte in animation.data]
    )
    cg.new_Pvariable(config[CONF_ID], data, len(animation.data))


# ---------------------------------------------------------------------------
# The `gif_player` LVGL widget
# ---------------------------------------------------------------------------

lv_gif_player_t = LvType("esphome::lvgl_gif::GifPlayer", parents=(LvCompound,))

lv_speed = LValidator(cv.float_range(min=0.05, max=20.0), cg.float_)


def _repeat_count(value):
    if isinstance(value, str) and value.lower() in ("forever", "infinite"):
        return 0
    return cv.int_range(min=1, max=65535)(value)


GIF_PLAYER_SCHEMA = {
    cv.Required(CONF_SRC): cv.use_id(GifAnimation),
    cv.Optional(CONF_SPEED, default=1.0): lv_speed,
    cv.Optional(CONF_MODE, default="loop"): cv.enum(MODES, lower=True),
    cv.Optional(CONF_REPEAT_COUNT, default="forever"): _repeat_count,
    cv.Optional(CONF_START_DELAY, default="0ms"): lv_milliseconds,
    cv.Optional(CONF_END_DELAY, default="0ms"): lv_milliseconds,
    cv.Optional(CONF_AUTO_START, default=True): cv.boolean,
    cv.Optional(CONF_PLAY_HIDDEN, default=False): cv.boolean,
}

GIF_PLAYER_MODIFY_SCHEMA = {
    cv.Optional(CONF_SRC): cv.use_id(GifAnimation),
    cv.Optional(CONF_SPEED): lv_speed,
    cv.Optional(CONF_MODE): cv.enum(MODES, lower=True),
    cv.Optional(CONF_REPEAT_COUNT): _repeat_count,
    cv.Optional(CONF_START_DELAY): lv_milliseconds,
    cv.Optional(CONF_END_DELAY): lv_milliseconds,
    cv.Optional(CONF_PLAY_HIDDEN): cv.boolean,
}


class GifPlayerType(WidgetType):
    def __init__(self):
        super().__init__(
            CONF_GIF_PLAYER,
            lv_gif_player_t,
            (CONF_MAIN,),
            GIF_PLAYER_SCHEMA,
            GIF_PLAYER_MODIFY_SCHEMA,
            # The player draws into a plain LVGL image object.
            lv_name=CONF_IMAGE,
        )

    def get_uses(self):
        return (CONF_IMAGE,)

    async def to_code(self, w: Widget, config):
        player = w.var
        # Settings first, so the animation starts with them already in place.
        if (speed := config.get(CONF_SPEED)) is not None:
            lv_add(player.set_speed(await lv_speed.process(speed)))
        if (mode := config.get(CONF_MODE)) is not None:
            lv_add(player.set_mode(mode))
        if (count := config.get(CONF_REPEAT_COUNT)) is not None:
            lv_add(player.set_repeat_count(count))
        if (delay := config.get(CONF_START_DELAY)) is not None:
            lv_add(player.set_start_delay(await lv_milliseconds.process(delay)))
        if (delay := config.get(CONF_END_DELAY)) is not None:
            lv_add(player.set_end_delay(await lv_milliseconds.process(delay)))
        if (play_hidden := config.get(CONF_PLAY_HIDDEN)) is not None:
            lv_add(player.set_play_hidden(play_hidden))
        if config.get(CONF_AUTO_START) is False:
            lv_add(player.pause())
        if (src := config.get(CONF_SRC)) is not None:
            lv_add(player.set_src(await cg.get_variable(src)))


gif_player_spec = GifPlayerType()


def _register_simple_action(name: str) -> None:
    @automation.register_action(
        f"lvgl.{CONF_GIF_PLAYER}.{name}",
        WidgetAction,
        cv.maybe_simple_value(
            {cv.Required(CONF_ID): cv.use_id(lv_gif_player_t)},
            key=CONF_ID,
        ),
        synchronous=True,
    )
    async def handler(config, action_id, template_arg, args):
        widgets = await get_widgets(config)

        async def call(w: Widget):
            lv_add(getattr(w.var, name)())

        return await action_to_code(widgets, call, action_id, template_arg, args)


for _name in ("play", "pause", "stop", "restart"):
    _register_simple_action(_name)
