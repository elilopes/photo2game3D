import unittest

import open3d_geometry


class Open3DGeometryTests(unittest.TestCase):
    def test_status_is_explicitly_optional(self):
        result = open3d_geometry.status()
        self.assertFalse(result["required"])
        self.assertTrue(result["source_preserved"])
        self.assertIn("available", result)

    def test_rejects_invalid_project_id(self):
        with self.assertRaises(ValueError):
            open3d_geometry.resolve_project_file("../escape", "scene.glb")

    def test_rejects_path_traversal(self):
        with self.assertRaises(ValueError):
            open3d_geometry.resolve_project_file("0123abcd", "../../outside.glb")

    def test_rejects_unsupported_extension(self):
        with self.assertRaises(ValueError):
            open3d_geometry.resolve_project_file("0123abcd", "model.exe")


if __name__ == "__main__":
    unittest.main()
