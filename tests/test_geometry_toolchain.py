import tempfile
import unittest
from pathlib import Path

import trimesh
import geometry_toolchain


class GeometryToolchainTests(unittest.TestCase):
    def test_status_reports_distinct_optional_tools(self):
        result = geometry_toolchain.status()
        for key in ("trimesh", "open3d", "pcl", "meshlab", "cloudcompare"):
            self.assertIn(key, result)
            self.assertIn("available", result[key])

    def test_trimesh_validation_reports_mesh_quality(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "box.glb"
            trimesh.creation.box().export(path)
            report = geometry_toolchain.validate_mesh_file(path)
            self.assertEqual(report["engine"], "Trimesh")
            self.assertTrue(report["valid_for_visualization"])
            self.assertEqual(report["metrics"]["triangles"], 12)
            self.assertTrue(report["metrics"]["watertight"])
            self.assertTrue(report["valid_for_physics"])

    def test_cleaning_writes_separate_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.glb"
            out = Path(tmp) / "out"
            trimesh.creation.box().export(source)
            original = source.read_bytes()
            result = geometry_toolchain.clean_with_trimesh(source, out, 1000)
            self.assertEqual(result["engine"], "Trimesh")
            self.assertTrue((out / result["artifact_file"]).is_file())
            self.assertEqual(source.read_bytes(), original)
            self.assertTrue(result["source_preserved"])

    def test_meshlab_filter_script_is_valid_xml(self):
        import xml.etree.ElementTree as ET
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "filters.mlx"
            geometry_toolchain._write_meshlab_script(path, 50000)
            root = ET.parse(path).getroot()
            self.assertEqual(root.tag, "FilterScript")
            names = [node.attrib["name"] for node in root.findall("filter")]
            self.assertIn("meshing_remove_duplicate_faces", names)
            self.assertIn("simplification_quadric_edge_collapse_decimation", names)


if __name__ == "__main__":
    unittest.main()
