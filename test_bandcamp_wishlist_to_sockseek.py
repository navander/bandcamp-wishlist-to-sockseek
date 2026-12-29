import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bandcamp_wishlist_to_sockseek import (
    CsvRow,
    export_wishlists,
    read_all_wishlist_items,
    read_wishlist_items,
)


class WishlistExportTests(unittest.TestCase):
    @staticmethod
    def page_with_data(data):
        blob = json.dumps(data)
        escaped = blob.replace("&", "&amp;").replace('"', "&quot;")
        return f'<div id="pagedata" data-blob="{escaped}"></div>'

    def test_reads_wishlist_items_from_bandcamp_page_data(self):
        page = self.page_with_data({
            "item_cache": {
                "wishlist": {
                    "42": {
                        "url": "https://example.bandcamp.com/album/release",
                        "item_type": "album",
                        "band_name": "Example Artist",
                        "item_title": "Release",
                    }
                }
            }
        })

        self.assertEqual(
            read_wishlist_items(page, "https://bandcamp.com/fan"),
            [CsvRow("Example Artist", "", "Release")],
        )

    def test_loads_remaining_items_from_public_wishlist_api(self):
        page = self.page_with_data({
            "fan_data": {"fan_id": 42},
            "wishlist_data": {
                "item_count": 3,
                "batch_size": 1,
                "last_token": "cursor-one",
            },
            "item_cache": {
                "wishlist": {
                    "a1": {
                        "item_url": "https://example.bandcamp.com/album/one",
                        "item_type": "album",
                        "band_name": "Example Artist",
                        "item_title": "One",
                    }
                }
            },
        })
        next_item = {
            "item_url": "https://example.bandcamp.com/album/two",
            "item_type": "album",
            "band_name": "Example Artist",
            "item_title": "Two",
        }
        final_item = {
            "item_url": "https://example.bandcamp.com/track/three",
            "item_type": "track",
            "band_name": "Example Artist",
            "item_title": "Song Three",
            "album_title": "Release",
        }
        with patch(
            "bandcamp_wishlist_to_sockseek.fetch_wishlist_batch",
            side_effect=[
                {
                    "items": [next_item],
                    "last_token": "cursor-two",
                    "more_available": True,
                },
                {
                    "items": [final_item],
                    "last_token": "cursor-three",
                    "more_available": False,
                },
            ],
        ) as fetch_batch:
            items = read_all_wishlist_items(page, "https://bandcamp.com/fan", 0, [None])

        self.assertEqual(len(items), 3)
        self.assertEqual(items[-1], CsvRow("Example Artist", "Song Three", "Release"))
        self.assertEqual(
            [call.args[1] for call in fetch_batch.call_args_list],
            ["cursor-one", "cursor-two"],
        )

    def test_export_writes_album_jobs_and_tracks_without_fetching_release_pages(self):
        wishlist = '<div id="pagedata" data-blob="{}"></div>'
        rows = [
            CsvRow("Example Artist", "", "Release"),
            CsvRow("Example Artist", "Song", "Release"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "sockseek.csv"
            with patch(
                "bandcamp_wishlist_to_sockseek.fetch_html",
                side_effect=[wishlist, wishlist],
            ), patch(
                "bandcamp_wishlist_to_sockseek.read_all_wishlist_items",
                side_effect=[rows, rows],
            ):
                count = export_wishlists(
                    ["https://bandcamp.com/fan-one", "https://bandcamp.com/fan-two"],
                    str(output),
                    0,
                )

            self.assertEqual(count, 2)
            self.assertEqual(
                output.read_bytes().decode("utf-8"),
                "Artist,Title,Album\r\n"
                "Example Artist,,Release\r\n"
                "Example Artist,Song,Release\r\n",
            )


if __name__ == "__main__":
    unittest.main()
