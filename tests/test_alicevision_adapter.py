import tempfile
import unittest
from pathlib import Path

import alicevision_adapter


class AliceVisionAdapterTests(unittest.TestCase):
    def test_status_is_optional(self):
        result = alicevision_adapter.status()
        self.assertFalse(result["required"])
        self.assertEqual(result["engine"], "AliceVision / Meshroom")
        self.assertIn("available", result)

    def test_rejects_invalid_job_id(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                alicevision_adapter.get_job(directory, "../escape")

    def test_rejects_missing_job(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                alicevision_adapter.get_job(directory, "0123456789ab")


if __name__ == "__main__":
    unittest.main()
