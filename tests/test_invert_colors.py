"""Cover live inversion and alpha handling without Raspberry Pi hardware."""
import importlib.util
from pathlib import Path
from shutil import which
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from led_backend.media_player import play_media_file
from shared.settings import SETTINGS_FILENAME, write_brightness, write_invert_colors
from web_server.app import create_app


class InvertColorsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.settings = self.folder / SETTINGS_FILENAME

    def test_setting_persists_and_accepts_only_booleans(self):
        app = create_app(self.folder, {"TESTING": True, "WEB_PASSWORD": ""})
        client = app.test_client()
        self.assertIn('id="invert-colors"', client.get("/").get_data(as_text=True))
        with client.session_transaction() as session:
            headers = {"X-CSRF-Token": session["csrf_token"]}
        url = "/api/invert-colors"
        self.assertEqual(client.get(url).json, {"invert_colors": False})
        self.assertEqual(client.post(url, json={"invert_colors": True}).status_code, 403)
        write_brightness(self.settings, 90)
        self.assertEqual(client.post(url, json={"invert_colors": True}, headers=headers).status_code, 200)
        for value in (None, "false", 0, 1):
            with self.subTest(value=value):
                self.assertEqual(client.post(url, json={"invert_colors": value}, headers=headers).status_code, 400)
        restarted = create_app(self.folder, {"TESTING": True, "WEB_PASSWORD": ""}).test_client()
        self.assertEqual(restarted.get(url).json, {"invert_colors": True})
        self.assertEqual(restarted.get("/api/brightness").json, {"brightness": 90})

    def test_still_redraws_from_original_pixels_on_each_toggle(self):
        image = Image.new("RGBA", (3, 1))
        image.putdata([(255, 0, 0, 0), (255, 0, 0, 128), (0, 0, 0, 255)])
        image.save(self.folder / "still.png")
        strip = Mock()
        driver = Mock()
        driver.PixelStrip.return_value = strip
        driver.Color.side_effect = lambda *rgb: rgb
        frames = []

        def capture_frame():
            frames.append([call.args[1] for call in strip.setPixelColor.call_args_list[-3:]])

        strip.show.side_effect = capture_frame
        clock = 0.0

        def toggle_while_waiting(seconds, should_stop):
            nonlocal clock
            for value in (True, False):
                clock += 0.1
                write_invert_colors(self.settings, value)
                self.assertFalse(should_stop())
            raise KeyboardInterrupt

        spec = importlib.util.spec_from_file_location(
            "invert_test_player", Path(__file__).resolve().parents[1] / "led_backend" / "player.py",
        )
        player = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"rpi_ws281x": driver}):
            spec.loader.exec_module(player)
        with patch.object(player, "INPUT_FOLDER", self.folder), \
                patch.object(player, "MATRIX_WIDTH", 3), patch.object(player, "MATRIX_HEIGHT", 1), \
                patch.object(player, "wait_for_stop", side_effect=toggle_while_waiting), \
                patch("shared.settings.monotonic", side_effect=lambda: clock), \
                self.assertRaises(KeyboardInterrupt):
            player.main()

        self.assertEqual(frames, [
            [(0, 0, 0), (128, 0, 0), (0, 0, 0)],
            [(255, 255, 255), (127, 255, 255), (255, 255, 255)],
            [(0, 0, 0), (128, 0, 0), (0, 0, 0)],
        ])

    def test_gif_frames_preserve_transparent_palette_entries(self):
        path = self.folder / "animation.gif"
        first = Image.new("RGBA", (2, 1), (0, 0, 0, 0))
        first.putpixel((1, 0), (255, 0, 0, 255))
        second = Image.new("RGBA", (2, 1), (0, 0, 0, 0))
        second.putpixel((1, 0), (0, 255, 0, 255))
        first.save(path, save_all=True, append_images=[second], duration=100, disposal=2)
        frames = []
        with patch("led_backend.media_player.wait_for_frame", side_effect=[False, True]):
            play_media_file(path, frames.append, (2, 1), 1)
        self.assertEqual([frame.getpixel((0, 0))[3] for frame in frames], [0, 0])
        self.assertEqual([frame.getpixel((1, 0)) for frame in frames], [
            (255, 0, 0, 255), (0, 255, 0, 255),
        ])

    @unittest.skipUnless(which("ffmpeg") and which("ffprobe"), "FFmpeg tools are unavailable")
    def test_video_frames_preserve_alpha(self):
        source = self.folder / "source.png"
        image = Image.new("RGBA", (2, 2), (0, 0, 0, 0))
        image.putpixel((1, 1), (255, 0, 0, 255))
        image.save(source)
        path = self.folder / "alpha.mov"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(source), "-c:v", "png", "-threads", "1", str(path)],
            check=True,
        )
        frames = []
        with patch("led_backend.media_player.wait_for_frame", return_value=True):
            play_media_file(path, frames.append, (2, 2), 1)
        self.assertEqual(frames[0].getpixel((0, 0))[3], 0)
        self.assertEqual(frames[0].getpixel((1, 1)), (255, 0, 0, 255))
