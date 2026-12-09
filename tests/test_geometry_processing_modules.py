import tempfile
import unittest
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image

import uv_mapping
import texture_projection
import mask_editor
import mesh_repair
import mesh_optimization
import glb_validator


class GeometryProcessingModulesTests(unittest.TestCase):
    def setUp(self):
        self.mesh = trimesh.creation.box(extents=(2, 2, 2))

    def test_uv_generation_for_arbitrary_mesh(self):
        result = uv_mapping.generate_uv(self.mesh, "auto")
        report = uv_mapping.validate_uv(result)
        self.assertTrue(report["valid"])
        self.assertEqual(np.asarray(result.visual.uv).shape, (len(result.vertices), 2))

    def test_texture_projection_and_composition(self):
        mesh = trimesh.Trimesh(
            vertices=[[-.5, -.5, 2], [.5, -.5, 2], [0, .5, 2]],
            faces=[[0, 2, 1]], process=False)
        image = np.full((32, 32, 3), [20, 120, 220], dtype=np.uint8)
        K = np.array([[10, 0, 16], [0, 10, 16], [0, 0, 1]], dtype=float)
        result = texture_projection.project_texture(mesh, image, np.eye(4), K)
        self.assertEqual(result["covered_vertices"], 3)
        colored = texture_projection.composite_vertex_colors(mesh, [result])
        self.assertTrue(np.all(np.asarray(colored.visual.vertex_colors)[:, :3] == [20, 120, 220]))

    def test_uv_texture_bake(self):
        mesh = trimesh.Trimesh(vertices=[[-.5,-.5,2],[.5,-.5,2],[0,.5,2]],
                               faces=[[0,1,2]], process=False)
        mesh = uv_mapping.generate_uv(mesh, "planar")
        image = np.full((32,32,3), [80,140,200], dtype=np.uint8)
        K = np.array([[10,0,16],[0,10,16],[0,0,1]], dtype=float)
        baked = texture_projection.bake_view_to_uv(mesh, image, np.eye(4), K, resolution=64)
        self.assertGreater(baked["covered_texels"], 0)
        self.assertEqual(baked["image"].size, (64,64))

    def test_multi_view_uv_texture_composition(self):
        mesh = trimesh.Trimesh(vertices=[[-.5,-.5,2],[.5,-.5,2],[0,.5,2]],
                               faces=[[0,1,2]], process=False)
        mesh = uv_mapping.generate_uv(mesh, "planar")
        image_a = np.full((32,32,3), [80,140,200], dtype=np.uint8)
        image_b = np.full((32,32,3), [180,40,20], dtype=np.uint8)
        K = np.array([[10,0,16],[0,10,16],[0,0,1]], dtype=float)
        views = [{"image":image_a,"world_to_camera":np.eye(4),"intrinsics":K},
                 {"image":image_b,"world_to_camera":np.eye(4),"intrinsics":K}]
        baked = texture_projection.bake_views_to_uv(mesh, views, resolution=64)
        self.assertEqual(len(baked["views"]), 2)
        self.assertGreater(baked["covered_texels"], 0)

    def test_mask_edit_operations(self):
        base = Image.new("L", (32, 32), 0)
        painted = mask_editor.paint(base, [(16, 16)], radius=3)
        self.assertGreater(np.asarray(painted).sum(), 0)
        expanded = mask_editor.morphology(painted, "dilate", 2)
        self.assertGreater(np.asarray(expanded).sum(), np.asarray(painted).sum())
        removed = mask_editor.combine(expanded, painted, "subtract")
        self.assertGreater(np.asarray(removed).sum(), 0)
        self.assertEqual(mask_editor.feather(painted, 1).size, (32, 32))

    def test_mesh_repair_is_non_destructive(self):
        original_faces = self.mesh.faces.copy()
        repaired, report = mesh_repair.repair_mesh(self.mesh)
        self.assertEqual(len(repaired.faces), len(self.mesh.faces))
        self.assertTrue(np.array_equal(self.mesh.faces, original_faces))
        self.assertIn("after", report)

    def test_voxel_remesh(self):
        remeshed, report = mesh_optimization.voxel_remesh(self.mesh, .25)
        self.assertGreater(len(remeshed.faces), 0)
        self.assertEqual(report["method"], "voxel_fill_marching_cubes")

    def test_glb_roundtrip_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.glb"
            path.write_bytes(self.mesh.export(file_type="glb"))
            report = glb_validator.validate_glb(path)
            self.assertTrue(report["valid"], report["errors"])
            self.assertEqual(report["mesh_count"], 1)

    def test_lod_level_zero_preserves_mesh(self):
        lods = mesh_optimization.generate_lods(self.mesh, ratios=(1.0,))
        self.assertEqual(len(lods), 1)
        self.assertEqual(len(lods[0]["mesh"].faces), len(self.mesh.faces))


if __name__ == "__main__":
    unittest.main()
