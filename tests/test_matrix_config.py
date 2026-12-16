"""Verify matrix configuration and consumers without Raspberry Pi hardware."""
import importlib.util
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from shared.config import read_matrix_size
from web_server.app import create_app


class MatrixConfigTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        root_patch = patch("shared.config.PROJECT_ROOT", self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        env_patch = patch.dict("os.environ", {}, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_defaults_and_independent_dimensions(self):
        self.assertEqual(read_matrix_size(), (20, 15))
        self.assertEqual(read_matrix_size({"LEDART_MATRIX_WIDTH": "32"}), (32, 15))
        self.assertEqual(read_matrix_size({"LEDART_MATRIX_HEIGHT": "8"}), (20, 8))

    def test_env_file_and_process_override(self):
        (self.root / ".env").write_text("LEDART_MATRIX_WIDTH=32\nLEDART_MATRIX_HEIGHT=8\n")
        self.assertEqual(read_matrix_size(), (32, 8))
        with patch.dict("os.environ", {"LEDART_MATRIX_WIDTH": "16"}):
            self.assertEqual(read_matrix_size(), (16, 8))

    def test_rejects_invalid_dimensions(self):
        for key in ("LEDART_MATRIX_WIDTH", "LEDART_MATRIX_HEIGHT"):
            for value in ("", "0", "-1", "1.5", "invalid"):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, key):
                    read_matrix_size({key: value})

    def test_custom_size_reaches_player_and_web_previews(self):
        (self.root / ".env").write_text("LEDART_MATRIX_WIDTH=7\nLEDART_MATRIX_HEIGHT=4\n")
        spec = importlib.util.spec_from_file_location(
            "matrix_test_player", Path(__file__).resolve().parents[1] / "led_backend" / "player.py",
        )
        player = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"rpi_ws281x": Mock()}):
            spec.loader.exec_module(player)
        self.assertEqual((player.MATRIX_WIDTH, player.MATRIX_HEIGHT, player.LED_COUNT), (7, 4, 28))
        self.assertEqual(player.xy_to_led_index(6, 0), 0)
        self.assertEqual(player.xy_to_led_index(5, 0), 7)
        self.assertEqual(
            {player.xy_to_led_index(x, y) for x in range(7) for y in range(4)},
            set(range(28)),
        )
        folder = self.root / "Input"
        folder.mkdir()
        image_path = folder / "test.png"
        Image.new("RGB", (40, 30)).save(image_path)
        with player.load_image(image_path) as image:
            self.assertEqual(image.size, (7, 4))
        client = create_app(folder, {"TESTING": True}).test_client()
        page = client.get("/").get_data(as_text=True)
        self.assertIn("7 × 4 LED MATRIX", page)
        self.assertIn("cropped to 7 × 4 pixels", page)
        response = client.get("/preview/test.png?matrix=1")
        self.assertEqual(response.status_code, 200)
        with Image.open(BytesIO(response.data)) as image:
            self.assertEqual(image.size, (7, 4))


if __name__ == "__main__":
    unittest.main()
