"""Persistent frame timing and GIF/video playback without LED hardware."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from led_backend.media_player import play_media_file
from shared.settings import (
    SETTINGS_FILENAME, PlaybackControls, read_brightness, read_display_seconds, read_frame_seconds,
    write_animation_speed, write_brightness, write_display_seconds, write_frame_seconds,
)
from web_server.app import create_app


class FrameDurationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.path = self.folder / SETTINGS_FILENAME
        self.client = create_app(self.folder, {"TESTING": True, "WEB_PASSWORD": ""}).test_client()
        self.client.get("/")
        with self.client.session_transaction() as session:
            self.headers = {"X-CSRF-Token": session["csrf_token"]}

    def save(self, value):
        return self.client.post("/api/frame-seconds", json={"frame_seconds": value}, headers=self.headers)

    def test_persistence_original_timing_and_other_settings(self):
        self.assertEqual(self.client.get("/api/frame-seconds").json, {"frame_seconds": None})
        write_display_seconds(self.path, 30)
        for value in (0.001, 0.1, 2, 86400, None):
            self.assertEqual(self.save(value).json, {"frame_seconds": value})
            self.assertEqual(read_frame_seconds(self.path), value)
            self.assertEqual(read_display_seconds(self.path), 30)
        self.save(0.25)
        other = create_app(self.folder, {"TESTING": True, "WEB_PASSWORD": ""}).test_client()
        self.assertEqual(other.get("/api/frame-seconds").json, {"frame_seconds": 0.25})
        self.assertEqual(self.client.get("/api/files").json["files"], [])

    def test_invalid_values_and_requests_preserve_setting(self):
        self.save(0.1)
        for value in (0, -1, 0.0001, 86401, True, False, "0.1", [], {}, float("nan"), float("inf")):
            with self.subTest(value=value):
                self.assertEqual(self.save(value).status_code, 400)
                self.assertEqual(read_frame_seconds(self.path), 0.1)
        for payload in ({}, [], None):
            self.assertEqual(self.client.post("/api/frame-seconds", json=payload,
                                             headers=self.headers).status_code, 400)
        self.assertEqual(self.client.post("/api/frame-seconds", json={"frame_seconds": 1}).status_code, 403)
        with patch("web_server.app.write_frame_seconds", side_effect=PermissionError):
            self.assertEqual(self.save(1).status_code, 503)

    def test_bad_settings_fall_back_to_original_timing(self):
        for content in ('broken', '[]', '{"frame_seconds":true}', '{"frame_seconds":0}'):
            self.path.write_text(content)
            self.assertIsNone(read_frame_seconds(self.path))
            write_frame_seconds(self.path, 0.2)
            self.assertEqual(read_frame_seconds(self.path), 0.2)

    def test_speed_and_brightness_save_independently(self):
        url = "/api/animation-speed"
        self.assertEqual(self.client.get(url).json, {"animation_speed": 100})
        write_display_seconds(self.path, 30)
        for speed in (0, 75, 200, 300):
            self.assertEqual(self.client.post(url, json={"animation_speed": speed}, headers=self.headers).json,
                             {"animation_speed": speed})
            self.assertEqual(self.client.post("/api/brightness", json={"brightness": 42},
                                              headers=self.headers).status_code, 200)
            self.assertEqual(self.client.get(url).json, {"animation_speed": speed})
            self.assertEqual(read_brightness(self.path), 42)
            self.assertEqual(read_display_seconds(self.path), 30)
        for invalid in (-1, 301, True, 0.5, "100", None):
            self.assertEqual(self.client.post(url, json={"animation_speed": invalid},
                                              headers=self.headers).status_code, 400)
        self.assertEqual(self.client.post(url, json={"animation_speed": 100}).status_code, 403)
        self.assertEqual(self.client.get(url).json, {"animation_speed": 300})

    def test_frozen_gif_resumes_at_new_speed_and_applies_brightness_during_wait(self):
        path = self.folder / "animation.gif"
        Image.new("RGB", (2, 2), "red").save(
            path, save_all=True, append_images=[Image.new("RGB", (2, 2), "blue")],
            duration=[200, 200], loop=0,
        )
        clock = 0.0
        events = []
        write_animation_speed(self.path, 0)
        strip = Mock()
        strip.setBrightness.side_effect = lambda value: events.append((value, clock))
        controls = PlaybackControls(strip, self.path, 255)

        def sleep(delay):
            nonlocal clock
            clock += delay
            if clock == 0.05:
                write_brightness(self.path, 42)
            elif clock == 0.1:
                write_animation_speed(self.path, 300)

        with patch("led_backend.media_player.monotonic", side_effect=lambda: clock), \
                patch("led_backend.media_player.sleep", side_effect=sleep), \
                patch("shared.settings.monotonic", side_effect=lambda: clock):
            play_media_file(
                path, lambda image: events.append((image.getpixel((0, 0)), clock)),
                (2, 2), 0.22, should_stop=lambda: controls.update() or False,
                get_speed=lambda: controls.animation_speed,
            )
        self.assertEqual([event[0] for event in events], [(255, 0, 0), 42, (0, 0, 255)])
        for event, expected_time in zip(events, (0, 0.05, 0.1 + 0.2 / 3)):
            self.assertAlmostEqual(event[1], expected_time)
        self.assertAlmostEqual(clock, 0.22)

    def playback_delays(self, path, seconds, frame_seconds, cv2=None):
        clock = [0.0]
        delays = []

        def wait(delay, should_stop):
            delays.append(delay)
            clock[0] += delay
            return False

        with patch("led_backend.media_player.monotonic", side_effect=lambda: clock[0]), \
                patch("led_backend.media_player.wait_for_stop", side_effect=wait), \
                patch.dict(sys.modules, {"cv2": cv2} if cv2 else {}):
            play_media_file(path, Mock(), (2, 2), seconds, frame_seconds=frame_seconds)
        return delays

    def test_gif_uses_embedded_or_fixed_timing_and_caps_last_frame(self):
        path = self.folder / "animation.gif"
        Image.new("RGB", (2, 2), "red").save(
            path, save_all=True, append_images=[Image.new("RGB", (2, 2), "blue")],
            duration=[100, 200], loop=0,
        )
        delays = self.playback_delays(path, 0.25, None)
        self.assertAlmostEqual(delays[0], 0.1)
        self.assertAlmostEqual(delays[1], 0.15)
        delays = self.playback_delays(path, 0.25, 0.2)
        self.assertAlmostEqual(delays[0], 0.2)
        self.assertAlmostEqual(delays[1], 0.05)

    def test_video_uses_fps_or_fixed_timing_and_releases_capture(self):
        cv2 = Mock()
        capture = cv2.VideoCapture.return_value
        capture.isOpened.return_value = True
        capture.get.return_value = 10
        capture.read.return_value = (True, object())
        # Keep this test independent of OpenCV/NumPy, which run on the Pi.
        image_patch = patch("led_backend.media_player.Image.fromarray", return_value=Image.new("RGB", (2, 2)))
        image_patch.start()
        self.addCleanup(image_patch.stop)
        for override, expected in ((None, 0.1), (0.2, 0.2)):
            delays = self.playback_delays(self.folder / "movie.mp4", 0.25, override, cv2)
            self.assertAlmostEqual(delays[0], expected)
            self.assertAlmostEqual(sum(delays), 0.25)
            capture.release.assert_called()
        capture.get.return_value = 0
        self.assertAlmostEqual(self.playback_delays(self.folder / "movie.mp4", 0.05, None, cv2)[0], 1 / 30)


if __name__ == "__main__":
    unittest.main()
