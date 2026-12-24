from pathlib import Path
from time import monotonic, sleep

from PIL import Image, ImageOps
from rpi_ws281x import Color, PixelStrip

from shared.config import INPUT_FOLDER, read_matrix_size
from led_backend.media_player import MEDIA_EXTENSIONS, fit_frame, is_media_file, play_media_file, wait_for_stop
from shared.settings import (
    DEFAULT_BRIGHTNESS, DEFAULT_DISPLAY_SECONDS, SETTINGS_FILENAME,
    PlaybackControls, order_media_paths, read_brightness, read_display_seconds, read_paused_files,
    read_frame_seconds,
)


# LED matrix configuration
MATRIX_WIDTH, MATRIX_HEIGHT = read_matrix_size()
LED_COUNT = MATRIX_WIDTH * MATRIX_HEIGHT

# LED strip configuration
LED_PIN = 18             # GPIO18
LED_FREQ_HZ = 800000     # WS2812 signal frequency
LED_DMA = 10             # DMA channel
LED_BRIGHTNESS = DEFAULT_BRIGHTNESS  # 0-255; used when no saved setting exists
LED_INVERT = False
LED_CHANNEL = 0

IMAGE_EXTENSIONS = {".bmp", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS | MEDIA_EXTENSIONS
DISPLAY_SECONDS = DEFAULT_DISPLAY_SECONDS  # Used when no saved duration exists
INPUT_POLL_SECONDS = 1.0


def find_display_files(folder: Path) -> list[Path]:
    """Return unpaused images and videos in playback order."""
    if not folder.is_dir():
        raise FileNotFoundError(f"Input folder does not exist: {folder}")

    settings_path = folder / SETTINGS_FILENAME
    paused = read_paused_files(settings_path)
    paths = (
        path
        for path in folder.iterdir()
        if path.is_file() and not path.is_symlink() and not path.name.startswith(".")
        and path.name not in paused and path.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    return order_media_paths(paths, settings_path)


def scan_display_files(folder: Path) -> dict[Path, tuple[int, int]]:
    """Snapshot filenames, modification times and sizes without loading images."""
    snapshot = {}
    for path in find_display_files(folder):
        try:
            stat = path.stat()
        except FileNotFoundError:
            # A file may be removed between listing the folder and reading its stat.
            continue
        snapshot[path] = (stat.st_mtime_ns, stat.st_size)
    return snapshot


def xy_to_led_index(x: int, y: int) -> int:
    """Map an image coordinate to the vertically snaked physical LED index.

    LED 0 is the top-right pixel. The rightmost column travels downward, the
    next column travels upward, and the direction alternates thereafter.
    """
    column_from_right = MATRIX_WIDTH - 1 - x
    column_start = column_from_right * MATRIX_HEIGHT

    if column_from_right % 2 == 0:
        return column_start + y
    return column_start + (MATRIX_HEIGHT - 1 - y)

def load_image(image_path: Path) -> Image.Image:
    """Load an image and crop/resize it to fill the LED matrix."""
    with Image.open(image_path) as source:
        return fit_frame(ImageOps.exif_transpose(source), (MATRIX_WIDTH, MATRIX_HEIGHT))


def display_image(strip: PixelStrip, image: Image.Image, *, invert_colors: bool = False) -> None:
    if image.mode == "RGBA":
        # Treat transparency as black before applying the color effect.
        image = Image.composite(image.convert("RGB"), Image.new("RGB", image.size), image.getchannel("A"))
    if invert_colors:
        image = ImageOps.invert(image)
    pixels = image.load()
    for y in range(MATRIX_HEIGHT):
        for x in range(MATRIX_WIDTH):
            red, green, blue = pixels[x, y]
            strip.setPixelColor(xy_to_led_index(x, y), Color(red, green, blue))
    strip.show()

def main() -> None:
    INPUT_FOLDER.mkdir(parents=True, exist_ok=True)
    settings_path = INPUT_FOLDER / SETTINGS_FILENAME
    initial_brightness = read_brightness(settings_path, LED_BRIGHTNESS)
    strip = PixelStrip(
        LED_COUNT,
        LED_PIN,
        LED_FREQ_HZ,
        LED_DMA,
        LED_INVERT,
        initial_brightness,
        LED_CHANNEL,
    )
    
    strip.begin()
    controls = PlaybackControls(strip, settings_path, initial_brightness)
    current_frame = None

    def display_media_frame(image: Image.Image) -> None:
        nonlocal current_frame
        current_frame = image
        display_image(strip, image, invert_colors=controls.invert_colors)

    def poll_controls() -> bool:
        previous_invert = controls.invert_colors
        controls.update()
        if current_frame is not None and previous_invert != controls.invert_colors:
            display_media_frame(current_frame)
        return False

    print(f"Watching {INPUT_FOLDER}. Press Ctrl+C to stop.")
    previous_snapshot = {}
    resume_after = None
    while True:
        poll_controls()
        snapshot = scan_display_files(INPUT_FOLDER)
        if not snapshot:
            current_frame = None
            resume_after = None
            display_image(strip, Image.new("RGB", (MATRIX_WIDTH, MATRIX_HEIGHT)))
            previous_snapshot = snapshot
            # Keep brightness responsive without scanning an empty library 20 times/second.
            wait_for_stop(INPUT_POLL_SECONDS, poll_controls)
            continue

        # Show newly added or replaced files first, then resume the slideshow.
        changed_paths = [
            path for path in snapshot
            if previous_snapshot.get(path) != snapshot[path]
        ]
        display_paths = changed_paths + [
            path for path in snapshot if path not in changed_paths
        ]
        if not changed_paths and resume_after in snapshot:
            display_paths = display_paths[display_paths.index(resume_after) + 1:]
        resume_after = None
        previous_snapshot = snapshot
        next_scan = 0.0

        def input_changed() -> bool:
            nonlocal next_scan
            poll_controls()
            now = monotonic()
            if now < next_scan:
                return False
            next_scan = now + INPUT_POLL_SECONDS
            return scan_display_files(INPUT_FOLDER) != snapshot

        for display_path in display_paths:
            if input_changed():
                break
            print(f"Displaying {display_path.name} on the LED matrix")
            try:
                display_seconds = read_display_seconds(settings_path, DISPLAY_SECONDS)
                if is_media_file(display_path):
                    play_media_file(
                        display_path,
                        display_media_frame,
                        (MATRIX_WIDTH, MATRIX_HEIGHT),
                        display_seconds,
                        should_stop=input_changed,
                        frame_seconds=read_frame_seconds(settings_path),
                        get_speed=lambda: controls.animation_speed,
                    )
                else:
                    image = load_image(display_path)
                    display_media_frame(image)
                    wait_for_stop(display_seconds, input_changed)
            except (OSError, ValueError, RuntimeError) as exc:
                # Uploads may be incomplete or disappear while being opened.
                print(f"Skipping {display_path.name}: {exc}")
                wait_for_stop(INPUT_POLL_SECONDS, poll_controls)
            # File changes can interrupt playback. Order changes apply between items.
            latest_snapshot = scan_display_files(INPUT_FOLDER)
            if latest_snapshot != snapshot:
                break
            if list(latest_snapshot) != list(snapshot):
                resume_after = display_path
                break


if __name__ == "__main__":
    main()
