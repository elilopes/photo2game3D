import json
import tempfile
import unittest
from pathlib import Path

import hybrid_asset_pipeline as pipeline


class HybridAssetPipelineTests(unittest.TestCase):
    def test_procedural_house_exports_valid_glb(self):
        scene = pipeline.build_procedural("house", {"width": 5, "depth": 4, "height": 3})
        self.assertGreater(len(scene.geometry), 5)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "house.glb"
            scene.export(path)
            self.assertTrue(path.is_file())
            self.assertGreater(path.stat().st_size, 100)

    def test_tree_and_rock_are_distinct(self):
        tree = pipeline.build_procedural("tree")
        rock = pipeline.build_procedural("rock")
        self.assertNotEqual(set(tree.geometry), set(rock.geometry))

    def test_generation_creates_versioned_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = pipeline.generate_candidate(tmp, "crate")
            folder = Path(tmp) / "hybrid" / result["version"]
            self.assertTrue((folder / "procedural.glb").is_file())
            self.assertTrue((folder / "hybrid.glb").is_file())
            manifest = json.loads((folder / "manifest.json").read_text())
            self.assertEqual(manifest["version"], result["version"])

    def test_critic_is_not_fabricated_when_unconfigured(self):
        result = pipeline._critic_request([], None, {})
        self.assertFalse(result["available"])
        self.assertIsNone(result["scores"])


if __name__ == "__main__":
    unittest.main()
