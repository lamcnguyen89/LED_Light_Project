"""Shared, persistent display settings without importing LED hardware."""
import json
import math
import os
from pathlib import Path
import tempfile
from time import monotonic

DEFAULT_BRIGHTNESS = 255
DEFAULT_DISPLAY_SECONDS = 600
DEFAULT_ANIMATION_SPEED = 100
SETTINGS_FILENAME = ".led-settings.json"
LIVE_SETTINGS_POLL_SECONDS = 0.05


def validate_brightness(value):
    if type(value) is not int or not 0 <= value <= 255:
        raise ValueError("Brightness must be an integer from 0 to 255.")
    return value


def read_brightness(path, default=DEFAULT_BRIGHTNESS):
    """Keep the current/default brightness when settings are missing or invalid."""
    try:
        settings = json.loads(Path(path).read_text(encoding="utf-8"))
        return validate_brightness(settings["brightness"])
    except (OSError, ValueError, KeyError, TypeError):
        return default


def validate_display_seconds(value):
    if type(value) is not int or value < 1 or value > 86400:
        raise ValueError("Display duration must be an integer from 1 to 86400 seconds.")
    return value


def read_display_seconds(path, default=DEFAULT_DISPLAY_SECONDS):
    """Use the default when the saved duration is missing or invalid."""
    try:
        settings = json.loads(Path(path).read_text(encoding="utf-8"))
        return validate_display_seconds(settings["display_seconds"])
    except (OSError, ValueError, KeyError, TypeError):
        return default


def write_display_seconds(path, value):
    write_setting(path, "display_seconds", validate_display_seconds(value))


def validate_frame_seconds(value):
    """None uses source timing; a number overrides each GIF/video frame delay."""
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or not 0.001 <= value <= 86400:
        raise ValueError("Frame duration must be a number from 0.001 to 86400 seconds, or null for original timing.")
    return value


def read_frame_seconds(path):
    try:
        settings = json.loads(Path(path).read_text(encoding="utf-8"))
        return validate_frame_seconds(settings["frame_seconds"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write_frame_seconds(path, value):
    write_setting(path, "frame_seconds", validate_frame_seconds(value))


def validate_animation_speed(value):
    if type(value) is not int or not 0 <= value <= 300:
        raise ValueError("Animation speed must be an integer from 0 to 300 percent.")
    return value


def read_animation_speed(path):
    try:
        settings = json.loads(Path(path).read_text(encoding="utf-8"))
        return validate_animation_speed(settings["animation_speed"])
    except (OSError, ValueError, KeyError, TypeError):
        return DEFAULT_ANIMATION_SPEED


def write_animation_speed(path, value):
    write_setting(path, "animation_speed", validate_animation_speed(value))


def write_brightness(path, value):
    write_setting(path, "brightness", validate_brightness(value))


def validate_invert_colors(value):
    if type(value) is not bool:
        raise ValueError("Invert colors must be true or false.")
    return value


def read_invert_colors(path, default=False):
    try:
        settings = json.loads(Path(path).read_text(encoding="utf-8"))
        return validate_invert_colors(settings["invert_colors"])
    except (OSError, ValueError, KeyError, TypeError):
        return default


def write_invert_colors(path, value):
    write_setting(path, "invert_colors", validate_invert_colors(value))


def order_media_paths(paths, settings_path):
    """Apply the saved filename order and append unlisted files alphabetically."""
    try:
        names = json.loads(Path(settings_path).read_text(encoding="utf-8"))["playback_order"]
    except (OSError, ValueError, KeyError, TypeError):
        names = []
    if not isinstance(names, list):
        names = []
    ranks = {}
    for index, name in enumerate(names):
        if isinstance(name, str):
            ranks.setdefault(name, index)
    return sorted(paths, key=lambda path: (ranks.get(path.name, len(names)), path.name.lower(), path.name))


def read_paused_files(path):
    """Return media names excluded from playback without removing their files."""
    try:
        names = json.loads(Path(path).read_text(encoding="utf-8"))["paused_files"]
        if isinstance(names, list):
            return {name for name in names if isinstance(name, str)}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return set()


def write_media_paused(path, name, paused):
    names = read_paused_files(path)
    if paused:
        names.add(name)
    else:
        names.discard(name)
    write_setting(path, "paused_files", sorted(names))


def write_setting(path, key, value):
    """Atomically update one setting while preserving the other controls."""
    path = Path(path)
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(settings, dict):
            settings = {}
    except (OSError, ValueError):
        settings = {}
    settings[key] = value
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".led-settings-", suffix=".tmp",
            mode="w", encoding="utf-8", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(settings, stream)
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class PlaybackControls:
    """Poll live display settings on the playback thread."""
    def __init__(self, strip, path, initial):
        self.strip = strip
        self.path = path
        self.current = initial
        self.animation_speed = DEFAULT_ANIMATION_SPEED
        self.invert_colors = False
        self.next_poll = 0.0

    def update(self):
        now = monotonic()
        if now < self.next_poll:
            return
        self.next_poll = now + LIVE_SETTINGS_POLL_SECONDS
        self.animation_speed = read_animation_speed(self.path)
        self.invert_colors = read_invert_colors(self.path, self.invert_colors)
        value = read_brightness(self.path, self.current)
        if value != self.current:
            self.strip.setBrightness(value)
            self.strip.show()
            self.current = value


BrightnessController = PlaybackControls
