import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from downloader import _windows_date_format_to_strftime
from table_columns import DEFAULT_COLUMNS, normalize_columns
from webapp_cache import clear_cache, directory_size, thumbnail_cache_key


class WebOnlyCoreTest(unittest.TestCase):
    def test_windows_short_date_tokens_are_substituted_once(self):
        self.assertEqual(_windows_date_format_to_strftime("dd.MM.yyyy"), "%d.%m.%Y")
        self.assertEqual(_windows_date_format_to_strftime("dddd, d MMMM yyyy"),
                         "%A, %#d %B %Y")

    def test_column_normalization_keeps_known_order_and_adds_defaults(self):
        columns = normalize_columns([
            {"id": "progress", "visible": False},
            {"id": "unknown", "visible": True},
            {"id": "progress", "visible": True},
            {"id": "title", "visible": True},
        ])
        ids = [column["id"] for column in columns]
        self.assertLess(ids.index("progress"), ids.index("title"))
        self.assertFalse(columns[ids.index("progress")]["visible"])
        self.assertEqual({column["id"] for column in columns},
                         {column["id"] for column in DEFAULT_COLUMNS})

    def test_web_cache_key_and_directory_helpers(self):
        self.assertEqual(thumbnail_cache_key("v", "url", ""),
                         thumbnail_cache_key("v", "url", ""))
        self.assertNotEqual(thumbnail_cache_key("v", "url", ""),
                            thumbnail_cache_key("v", "url", "1"))
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir)
            (path / "one").write_bytes(b"abc")
            (path / "two").write_bytes(b"de")
            self.assertEqual(directory_size(path), 5)
            self.assertEqual(clear_cache(path), 2)
            self.assertEqual(directory_size(path), 0)

    def test_theme_resolves_without_qt(self):
        import theme

        with patch.object(theme, "detect_system_theme", return_value="light"):
            self.assertEqual(theme.resolve_theme("auto"), "light")
        self.assertEqual(set(theme.THEMES), {"dark", "light"})


if __name__ == "__main__":
    unittest.main()
