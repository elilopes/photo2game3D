import unittest

import open3d_fusion


class Open3DFusionTests(unittest.TestCase):
    def test_job_ids_are_strictly_validated(self):
        self.assertEqual(open3d_fusion.validate_job_id("012345abcdef"), "012345abcdef")
        for value in ("../escape", "0123", "012345ABCDEf", None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    open3d_fusion.validate_job_id(value)

    def test_status_is_optional_and_preserves_sources(self):
        result = open3d_fusion.status()
        self.assertFalse(result["required"])
        self.assertTrue(result["source_preserved"])
        self.assertIn("available", result)


if __name__ == "__main__":
    unittest.main()
