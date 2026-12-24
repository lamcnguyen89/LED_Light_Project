"""Verify pause filtering and panel clearing without Raspberry Pi hardware."""
import importlib.util
from itertools import count
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from shared.settings import SETTINGS_FILENAME, write_media_paused, write_setting


class PausePlaybackTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "pause_test_player", Path(__file__).resolve().parents[1] / "led_backend" / "player.py",
        )
        self.player = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"rpi_ws281x": Mock()}):
            spec.loader.exec_module(self.player)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)

    def test_pause_removes_all_media_types_from_live_snapshot_and_unpause_restores(self):
        for name in ("still.png", "animation.gif", "movie.mp4"):
            path = self.folder / name
            path.write_bytes(b"media")
            before = self.player.scan_display_files(self.folder)
            self.assertIn(path, before)
            write_media_paused(self.folder / SETTINGS_FILENAME, name, True)
            self.assertNotIn(path, self.player.scan_display_files(self.folder))
            self.assertTrue(path.exists())
            write_media_paused(self.folder / SETTINGS_FILENAME, name, False)
            self.assertEqual(self.player.scan_display_files(self.folder), before)

    def test_all_paused_clears_panel_instead_of_leaving_last_frame(self):
        (self.folder / "still.png").write_bytes(b"media")
        write_media_paused(self.folder / SETTINGS_FILENAME, "still.png", True)
        with patch.object(self.player, "INPUT_FOLDER", self.folder), \
                patch.object(self.player, "display_image") as display, \
                patch.object(self.player, "wait_for_stop", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.player.main()
        image = display.call_args.args[1]
        self.assertEqual(image.size, (20, 15))
        self.assertIsNone(image.getbbox())

    def test_reordering_finishes_the_current_item_and_resumes_in_the_new_order(self):
        settings = self.folder / SETTINGS_FILENAME
        for name in ("a.png", "b.png", "c.png", "d.png", "paused.png"):
            (self.folder / name).touch()
        write_media_paused(settings, "paused.png", True)
        played = []

        def load_image(path):
            played.append(path.name)
            return Mock()

        def wait_for_item(seconds, should_stop):
            if len(played) == 1:
                write_setting(settings, "playback_order", ["d.png", "a.png", "paused.png", "c.png", "b.png"])
                self.assertFalse(should_stop())
            if len(played) == 5:
                raise KeyboardInterrupt
            return False

        with patch.object(self.player, "INPUT_FOLDER", self.folder), \
                patch.object(self.player, "load_image", side_effect=load_image), \
                patch.object(self.player, "display_image"), \
                patch.object(self.player, "monotonic", side_effect=count()), \
                patch.object(self.player, "wait_for_stop", side_effect=wait_for_item), \
                self.assertRaises(KeyboardInterrupt):
            self.player.main()
        self.assertEqual(played, ["a.png", "c.png", "b.png", "d.png", "a.png"])
