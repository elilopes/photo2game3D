import tempfile
import unittest
from pathlib import Path

import mapanything_adapter


class MapAnythingAdapterTests(unittest.TestCase):
    def test_status_is_optional_and_apache_by_default(self):
        result = mapanything_adapter.status()
        self.assertFalse(result["required"])
        self.assertEqual(result["license"], "Apache-2.0")
        self.assertIn("available", result)

    def test_rejects_invalid_job_id(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                mapanything_adapter.get_job(directory, "../escape")

    def test_rejects_job_path_outside_project(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                mapanything_adapter.get_job(directory, "0123456789ab")


if __name__ == "__main__":
    unittest.main()
