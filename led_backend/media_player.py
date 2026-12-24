from fractions import Fraction
import json
from pathlib import Path
from shutil import which
import subprocess
from time import monotonic, sleep
from typing import Callable, Optional

from PIL import Image, ImageOps, ImageSequence

from shared.settings import LIVE_SETTINGS_POLL_SECONDS


GIF_EXTENSIONS = {".gif"}
VIDEO_EXTENSIONS = {".avi", ".m4v", ".mkv", ".mov", ".mp4", ".webm"}
MEDIA_EXTENSIONS = GIF_EXTENSIONS | VIDEO_EXTENSIONS

DisplayFrame = Callable[[Image.Image], None]
StopPlayback = Callable[[], bool]
AnimationSpeed = Callable[[], int]


def wait_for_stop(seconds: float, should_stop: StopPlayback = None) -> bool:
    """Wait for a frame/display duration, polling for live controls and changes."""
    end_time = monotonic() + seconds
    while True:
        if should_stop is not None and should_stop():
            return True
        remaining = end_time - monotonic()
        if remaining <= 0:
            return False
        sleep(min(LIVE_SETTINGS_POLL_SECONDS, remaining) if should_stop is not None else remaining)


def wait_for_frame(
    frame_delay: float, end_time: float, should_stop: StopPlayback, get_speed: AnimationSpeed,
) -> bool:
    if get_speed is None:
        return wait_for_stop(min(frame_delay, max(0, end_time - monotonic())), should_stop)

    # Track the unscaled time left in this frame so a speed change takes effect
    # during the wait, even if the current frame is frozen at 0%.
    remaining = frame_delay
    while True:
        if should_stop is not None and should_stop():
            return True
        now = monotonic()
        if now >= end_time:
            return False
        rate = get_speed() / 100
        frame_end = min(end_time, now + remaining / rate) if rate else end_time
        if frame_end <= now:
            return False
        sleep(min(frame_end - now, LIVE_SETTINGS_POLL_SECONDS))
        after_sleep = monotonic()
        if after_sleep >= frame_end:
            return False
        remaining -= (after_sleep - now) * rate


def is_media_file(path: Path) -> bool:
    """Return True when the file should be played frame-by-frame."""
    return path.suffix.lower() in MEDIA_EXTENSIONS


def fit_frame(frame: Image.Image, matrix_size: tuple[int, int]) -> Image.Image:
    """Fit a frame to the matrix while preserving any transparency."""
    has_alpha = any(band in ("A", "a") for band in frame.getbands()) or "transparency" in frame.info
    return ImageOps.fit(
        frame.convert("RGBA" if has_alpha else "RGB"),
        matrix_size,
        method=Image.Resampling.LANCZOS,
    )


def play_media_file(
    media_path: Path,
    display_frame: DisplayFrame,
    matrix_size: tuple[int, int],
    play_seconds: float,
    should_stop: StopPlayback = None,
    frame_seconds: float = None,
    get_speed: AnimationSpeed = None,
) -> None:
    """Play a GIF or video file for the requested number of seconds."""
    suffix = media_path.suffix.lower()

    if suffix in GIF_EXTENSIONS:
        play_gif(media_path, display_frame, matrix_size, play_seconds, should_stop, frame_seconds, get_speed)
        return

    if suffix in VIDEO_EXTENSIONS:
        play_video(media_path, display_frame, matrix_size, play_seconds, should_stop, frame_seconds, get_speed)
        return

    raise ValueError(f"Unsupported media file: {media_path}")


def play_gif(
    gif_path: Path,
    display_frame: DisplayFrame,
    matrix_size: tuple[int, int],
    play_seconds: float,
    should_stop: StopPlayback = None,
    frame_seconds: float = None,
    get_speed: AnimationSpeed = None,
) -> None:
    """Play an animated GIF for the requested number of seconds."""
    end_time = monotonic() + play_seconds

    with Image.open(gif_path) as source:
        while monotonic() < end_time:
            for frame in ImageSequence.Iterator(source):
                if should_stop is not None and should_stop():
                    return
                image = fit_frame(ImageOps.exif_transpose(frame), matrix_size)
                display_frame(image)

                duration_ms = frame.info.get("duration", 100)
                frame_delay = frame_seconds if frame_seconds is not None else duration_ms / 1000
                if wait_for_frame(frame_delay, end_time, should_stop, get_speed):
                    return

                if monotonic() >= end_time:
                    break


def probe_video_alpha(video_path: Path) -> tuple[bool, Optional[str], float]:
    """Find an alpha channel, including WebM's separately encoded alpha plane."""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "V:0",
                "-show_entries", "stream=codec_name,pix_fmt,avg_frame_rate:stream_tags=alpha_mode",
                "-of", "json", str(video_path.resolve()),
            ],
            capture_output=True, check=True, timeout=5,
        )
        stream = json.loads(result.stdout)["streams"][0]
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
        return False, None, 0

    tags = {name.lower(): value for name, value in stream.get("tags", {}).items()}
    pixel_format = stream.get("pix_fmt", "")
    alpha_mode = tags.get("alpha_mode") == "1"
    has_alpha = alpha_mode or pixel_format.startswith(
        ("yuva", "gbrap", "rgba", "bgra", "argb", "abgr", "ya", "ayuv", "vuya", "pal8")
    )
    codec = stream.get("codec_name")
    decoder = {"vp8": "libvpx", "vp9": "libvpx-vp9"}.get(codec) if alpha_mode else None
    try:
        fps = float(Fraction(stream.get("avg_frame_rate", "0")))
    except (ValueError, ZeroDivisionError):
        fps = 0
    return has_alpha, decoder, fps


def play_alpha_video(
    ffmpeg: str, video_path: Path, decoder: Optional[str], display_frame: DisplayFrame,
    matrix_size: tuple[int, int], play_seconds: float, frame_delay: float,
    should_stop: StopPlayback, get_speed: AnimationSpeed,
) -> None:
    width, height = matrix_size
    filters = (
        f"setsar=1,format=rgba,scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={width}:{height}"
    )
    command = [ffmpeg, "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-stream_loop", "-1"]
    if decoder is not None:
        command.extend(["-c:v", decoder])
    command.extend([
        "-i", str(video_path.resolve()), "-map", "0:V:0", "-vf", filters, "-pix_fmt", "rgba",
        "-vsync", "0", "-threads", "1", "-f", "rawvideo", "pipe:1",
    ])
    frame_bytes = width * height * 4
    end_time = monotonic() + play_seconds
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        try:
            while monotonic() < end_time:
                if should_stop is not None and should_stop():
                    return
                data = process.stdout.read(frame_bytes)
                if len(data) != frame_bytes:
                    raise RuntimeError(f"Could not decode an alpha video frame: {video_path}")
                display_frame(Image.frombytes("RGBA", matrix_size, data))
                if wait_for_frame(frame_delay, end_time, should_stop, get_speed):
                    return
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()


def play_video(
    video_path: Path,
    display_frame: DisplayFrame,
    matrix_size: tuple[int, int],
    play_seconds: float,
    should_stop: StopPlayback = None,
    frame_seconds: float = None,
    get_speed: AnimationSpeed = None,
) -> None:
    """Play a video file for the requested number of seconds."""
    ffmpeg = which("ffmpeg")
    if ffmpeg:
        has_alpha, decoder, fps = probe_video_alpha(video_path)
        if has_alpha:
            frame_delay = frame_seconds if frame_seconds is not None else (1 / fps if fps > 0 else 1 / 30)
            play_alpha_video(
                ffmpeg, video_path, decoder, display_frame, matrix_size, play_seconds,
                frame_delay, should_stop, get_speed,
            )
            return

    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError(
            "Video playback requires OpenCV. Install it with: "
            "python3 -m pip install opencv-python"
        ) from exc

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError(f"Could not open video file: {video_path}")

    fps = capture.get(cv2.CAP_PROP_FPS)
    frame_delay = frame_seconds if frame_seconds is not None else (1 / fps if fps and fps > 0 else 1 / 30)
    end_time = monotonic() + play_seconds

    try:
        while monotonic() < end_time:
            if should_stop is not None and should_stop():
                return
            ok, frame = capture.read()
            if not ok:
                capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                continue

            rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            image = fit_frame(Image.fromarray(rgb_frame), matrix_size)
            display_frame(image)
            if wait_for_frame(frame_delay, end_time, should_stop, get_speed):
                return
    finally:
        capture.release()
