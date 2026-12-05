import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import os
import unittest

from adapter.churchtools import ResourceBookingsRetriever


class ChurchToolsCachePathTest(unittest.TestCase):

    def test_bookings_cache_uses_the_data_directory(self):
        retriever = ResourceBookingsRetriever.__new__(ResourceBookingsRetriever)
        retriever.data_dir = os.path.join("data", "addon")

        self.assertEqual(
            retriever.all_resources_events_cache_file_name(),
            os.path.join("data", "addon", "churchtools_resource_events.json"),
        )


if __name__ == "__main__":
    unittest.main()
