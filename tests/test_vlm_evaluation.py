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

    def test_component_inventory_and_targeted_refinement_only_change_selected_node(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.glb"
            target = Path(tmp) / "target.glb"
            scene = trimesh.Scene()
            first = trimesh.creation.box(extents=(1, 1, 1))
            first.visual.face_colors = [180, 80, 40, 255]
            first.visual.material = trimesh.visual.material.PBRMaterial(name="wood")
            second = trimesh.creation.box(extents=(2, 1, 1))
            second.visual.face_colors = [40, 100, 180, 255]
            second.visual.material = trimesh.visual.material.PBRMaterial(name="stone")
            scene.add_geometry(first, node_name="front_door", geom_name="door_mesh")
            scene.add_geometry(second, node_name="stone_wall", geom_name="wall_mesh",
                               transform=trimesh.transformations.translation_matrix([4, 0, 0]))
            scene.export(source)
            source_bytes = source.read_bytes()
            inventory = vlm.component_inventory(source)
            self.assertEqual({x["target_node"] for x in inventory}, {"front_door", "stone_wall"})
            door = next(x for x in inventory if x["target_node"] == "front_door")
            wall_before = next(x for x in inventory if x["target_node"] == "stone_wall")
            result = vlm.apply_semantic_operations(source, target, [{
                "operation": "scale_component", "axis": "x", "factor": 1.1,
                "component_id": door["component_id"], "target_node": door["target_node"],
                "target_geometry": door["target_geometry"], "reason": "widen door"
            }], inventory)
            self.assertEqual(result["components_modified"], [door["component_id"]])
            after = vlm.component_inventory(target)
            wall_after = next(x for x in after if x["target_node"] == "stone_wall")
            door_after = next(x for x in after if x["target_node"] == "front_door")
            self.assertEqual(wall_before["bounds_min"], wall_after["bounds_min"])
            self.assertEqual(wall_before["bounds_max"], wall_after["bounds_max"])
            self.assertNotEqual(door["dimensions"], door_after["dimensions"])
            self.assertEqual(source.read_bytes(), source_bytes)
            loaded = trimesh.load(target, force="scene", process=False)
            self.assertEqual(loaded.geometry["door_mesh"].visual.material.name, "wood")
            self.assertEqual(loaded.geometry["wall_mesh"].visual.material.name, "stone")

    def test_semantic_refinement_can_isolate_disconnected_island_inside_one_mesh_node(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "combined.glb"
            target = Path(tmp) / "island_refined.glb"
            left = trimesh.creation.box(extents=(1, 1, 1))
            right = trimesh.creation.box(extents=(1, 1, 1))
            right.apply_translation([3, 0, 0])
            combined = trimesh.util.concatenate([left, right])
            combined.visual.face_colors = [130, 90, 50, 255]
            combined.visual.material = trimesh.visual.material.PBRMaterial(name="shared_material")
            scene = trimesh.Scene()
            scene.add_geometry(combined, node_name="merged_building_parts", geom_name="merged_mesh")
            scene.export(source)
            inventory = vlm.component_inventory(source)
            self.assertEqual(len(inventory), 2)
            selected = inventory[1]
            self.assertIsNotNone(selected["component_index"])
            vlm.apply_semantic_operations(source, target, [{
                "operation": "translate_component", "axis": "x", "amount": 0.2,
                "component_id": selected["component_id"], "target_node": selected["target_node"],
                "target_geometry": selected["target_geometry"]
            }], inventory)
            refined = trimesh.load(target, force="scene", process=False)
            self.assertGreaterEqual(len(refined.graph.nodes_geometry), 2)
            self.assertTrue(any(getattr(g.visual.material, "name", None) == "shared_material"
                                for g in refined.geometry.values()))
            self.assertEqual(len(trimesh.load(source, force="scene", process=False).geometry["merged_mesh"].faces),
                             len(combined.faces))

    def test_vlm_component_references_are_verified_against_inventory(self):
        inventory = [{"component_id": "node:door", "target_node": "door", "target_geometry": "door_geo"}]
        data = {"corrections": [
            {"operation": "scale_component", "axis": "x", "factor": 1.05,
             "component_id": "node:door", "target_node": "door"},
            {"operation": "scale_component", "axis": "x", "factor": 1.05,
             "component_id": "node:missing", "target_node": "missing"}
        ], "issues": [
            {"component_id": "node:door", "target_node": "door", "issue": "door too narrow"},
            {"component_id": "node:missing", "target_node": "missing", "issue": "unbound"}
        ]}
        bound = vlm.bind_component_targets(data, inventory)
        self.assertEqual(len(bound["corrections"]), 1)
        self.assertEqual(bound["corrections"][0]["target_geometry"], "door_geo")
        self.assertEqual(bound["issues"][0]["component_binding"], "verified")
        self.assertEqual(bound["issues"][1]["component_binding"], "unresolved")

    def test_semantic_refinement_rejects_unknown_component(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.glb"
            target = Path(tmp) / "target.glb"
            trimesh.creation.box().export(source)
            inventory = vlm.component_inventory(source)
            with self.assertRaises(ValueError):
                vlm.apply_semantic_operations(source, target, [{
                    "operation": "translate_component", "axis": "x", "amount": 0.1,
                    "component_id": "node:not-real", "target_node": "not-real"
                }], inventory)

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
