import tempfile
import unittest
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image

import semantic_surface_segmentation as semantic


class SemanticSurfaceSegmentationTests(unittest.TestCase):
    def _grid_scene(self):
        vertices = []
        for y in range(6):
            for x in range(6):
                vertices.append([float(x), float(y), 0.08 * float(x)])
        faces = []
        for y in range(5):
            for x in range(5):
                a = y * 6 + x
                faces.extend([[a, a + 1, a + 6], [a + 1, a + 7, a + 6]])
        mesh = trimesh.Trimesh(vertices=np.asarray(vertices), faces=np.asarray(faces), process=False)
        mesh.visual = trimesh.visual.texture.TextureVisuals(
            uv=np.asarray([[x / 5, y / 5] for y in range(6) for x in range(6)]),
            material=trimesh.visual.material.PBRMaterial(name="facade_plaster"))
        scene = trimesh.Scene()
        scene.add_geometry(mesh, node_name="continuous_facade", geom_name="facade_surface")
        return scene, mesh

    def test_six_camera_face_id_buffers_are_created_and_have_visibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            cube = trimesh.creation.box(extents=(2, 2, 2))
            scene = trimesh.Scene(cube)
            source = Path(tmp) / "facade.glb"
            scene.export(source)
            result = semantic.build_face_id_views(source, Path(tmp) / "segmentation", 96)
            self.assertEqual(set(result["views"]), set(semantic.VIEWS))
            self.assertEqual(result["face_count"], 12)
            for view in semantic.VIEWS:
                with np.load(Path(tmp) / "segmentation" / f"{view}_face_ids.npz") as data:
                    self.assertEqual(data["face_ids"].shape, (96, 96))
                    self.assertGreater(int(np.count_nonzero(data["face_ids"])), 0)

    def test_six_semantic_masks_project_to_faces_and_regions(self):
        with tempfile.TemporaryDirectory() as tmp:
            scene, _ = self._grid_scene()
            source = Path(tmp) / "facade.glb"
            scene.export(source)
            version = Path(tmp) / "hybrid" / "v123"
            version.mkdir(parents=True)
            (version / "hybrid.glb").write_bytes(source.read_bytes())
            semantic.build_face_id_views(version / "hybrid.glb", version / "segmentation", 96)
            masks = {}
            for view in semantic.VIEWS:
                path = Path(tmp) / f"{view}_mask.png"
                Image.fromarray(np.full((96, 96), 255, dtype=np.uint8)).save(path)
                masks[view] = path
            result = semantic.project_semantic_masks(version, "parede", masks, min_votes=1)
            self.assertTrue(result["selected_face_ids"])
            self.assertTrue(result["regions"])
            self.assertEqual(len(result["camera_evidence"]), 6)
            self.assertTrue((version / "segmentation" / "semantic_regions.json").is_file())

    def test_manual_face_selection_persists_region_and_camera_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            scene, _ = self._grid_scene()
            source = Path(tmp) / "source.glb"
            scene.export(source)
            version = Path(tmp) / "hybrid" / "v123"
            version.mkdir(parents=True)
            (version / "hybrid.glb").write_bytes(source.read_bytes())
            built = semantic.build_face_id_views(version / "hybrid.glb", version / "segmentation", 96)
            camera = built["views"]["front"]["camera"]
            self.assertEqual(len(camera["eye"]), 3)
            result = semantic.project_manual_face_selection(version, "janela", [{
                "node": "continuous_facade", "geometry": "",
                "face_indices": [0, 1, 2, 3]
            }])
            self.assertEqual(sum(r["face_count"] for r in result["regions"]), 4)
            self.assertEqual(len(result["selected_face_ids"]), 4)

    def test_local_refinement_preserves_topology_uv_and_material(self):
        with tempfile.TemporaryDirectory() as tmp:
            scene, original_mesh = self._grid_scene()
            source = Path(tmp) / "source.glb"
            target = Path(tmp) / "refined.glb"
            scene.export(source)
            loaded = trimesh.load(source, force="scene", process=False)
            mesh = loaded.geometry["facade_surface"]
            # Select the left half of the continuous surface, leaving a shared boundary.
            selected = np.flatnonzero(mesh.triangles_center[:, 0] < 2.2).tolist()
            region = {"region_id": "door_region", "label": "porta",
                      "node": "continuous_facade", "geometry": "facade_surface",
                      "face_indices": selected}
            uv_before = np.asarray(mesh.visual.uv).copy()
            faces_before = np.asarray(mesh.faces).copy()
            vertices_before = np.asarray(mesh.vertices).copy()
            result = semantic.refine_semantic_region(source, target, region,
                {"operation": "scale", "axis": "x", "factor": 1.08}, falloff_rings=2)
            self.assertTrue(target.is_file())
            edited_scene = trimesh.load(target, force="scene", process=False)
            edited = next(g for name, g in edited_scene.geometry.items()
                          if "__semantic_door_region" in name)
            np.testing.assert_array_equal(edited.faces, faces_before)
            np.testing.assert_array_equal(edited.visual.uv, uv_before)
            self.assertEqual(edited.visual.material.name, "facade_plaster")
            self.assertEqual(len(edited.vertices), len(vertices_before))
            self.assertFalse(np.allclose(edited.vertices, vertices_before))
            self.assertEqual(result["faces_modified"], len(selected))
            self.assertIn("peso zero na borda", result["continuity"])

    def test_mask_dimensions_are_validated(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.png"
            Image.fromarray(np.zeros((10, 10), dtype=np.uint8)).save(path)
            with self.assertRaises(ValueError):
                semantic._load_mask(path, 96)


if __name__ == "__main__":
    unittest.main()
