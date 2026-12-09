import json
import tempfile
import unittest
from pathlib import Path

import trimesh
import vlm_evaluation as vlm


class VLMProviderTests(unittest.TestCase):
    def test_registry_contains_qwen_and_moondream(self):
        registry = vlm.registry()
        ids = {item["id"] for item in registry["providers"]}
        self.assertIn("qwen_vl_chat", ids)
        self.assertIn("moondream2", ids)

    def test_config_is_project_scoped_and_does_not_store_api_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = vlm.save_config(tmp, {
                "provider_id": "qwen_vl_chat", "mode": "vlm",
                "endpoint": "http://127.0.0.1:8000/v1/chat/completions",
                "model": "Qwen/Qwen-VL-Chat", "local_model_path": ""
            })
            path = Path(tmp) / "hybrid" / "vlm_config.json"
            stored = path.read_text(encoding="utf-8")
            self.assertEqual(vlm.get_config(tmp)["provider_id"], "qwen_vl_chat")
            self.assertNotIn("api_key", stored.lower())
            self.assertEqual(config["mode"], "vlm")

    def test_each_provider_keeps_its_own_endpoint_and_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            vlm.save_config(tmp, {"provider_id": "qwen_vl_chat", "mode": "vlm",
                "endpoint": "http://localhost:8001/v1/chat/completions", "model": "Qwen/local"})
            vlm.save_config(tmp, {"provider_id": "moondream2", "mode": "vlm",
                "endpoint": "http://localhost:8002/v1/chat/completions", "model": "moondream/remote"})
            config_file = Path(tmp) / "hybrid" / "vlm_config.json"
            raw = json.loads(config_file.read_text(encoding="utf-8"))
            self.assertEqual(raw["providers"]["qwen_vl_chat"]["endpoint"], "http://localhost:8001/v1/chat/completions")
            self.assertEqual(raw["providers"]["moondream2"]["endpoint"], "http://localhost:8002/v1/chat/completions")
            self.assertEqual(vlm.get_config(tmp)["provider_id"], "moondream2")

    def test_geometry_only_mode_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            vlm.save_config(tmp, {"provider_id": "moondream2", "mode": "geometry_only"})
            result = vlm.evaluate_visual(tmp, "crate", [], None)
            self.assertEqual(result["status"], "skipped_geometry_only")
            self.assertIsNone(result["scores"])

    def test_refinement_operations_are_bounded(self):
        accepted = vlm.validate_operations([
            {"operation": "scale_axis", "axis": "x", "factor": 1.1},
            {"operation": "scale_axis", "axis": "y", "factor": 2.0},
            {"operation": "execute_code", "axis": "all"},
            {"operation": "translate_axis", "axis": "z", "amount": 0.1},
        ])
        self.assertEqual(len(accepted), 2)
        self.assertEqual(accepted[0]["factor"], 1.1)

    def test_parse_requires_complete_scores(self):
        answer = {"scores": {key: 80 for key in vlm.SCORE_KEYS}, "issues": [], "corrections": []}
        parsed = vlm.parse_answer(json.dumps(answer))
        self.assertEqual(parsed["scores"]["overall"], 80)
        with self.assertRaises(ValueError):
            vlm.parse_answer('{"scores":{"overall":90}}')

    def test_apply_operations_creates_new_glb_without_mutating_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.glb"
            target = Path(tmp) / "refined.glb"
            trimesh.creation.box(extents=(1, 1, 1)).export(source)
            before = source.read_bytes()
            result = vlm.apply_operations(source, target, [
                {"operation": "scale_axis", "axis": "x", "factor": 1.1}
            ])
            self.assertTrue(target.is_file())
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual(len(result["operations_applied"]), 1)
            self.assertNotEqual(trimesh.load(source).extents[0], trimesh.load(target).extents[0])


if __name__ == "__main__":
    unittest.main()
