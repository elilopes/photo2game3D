import json
import tempfile
import unittest
from pathlib import Path

import alicevision_adapter


class AliceVisionAdapterTests(unittest.TestCase):
    def test_status_is_optional(self):
        result = alicevision_adapter.status()
        self.assertFalse(result["required"])
        self.assertEqual(result["engine"], "Meshroom / AliceVision")
        self.assertIn("available", result)

    def test_rejects_invalid_job_id(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                alicevision_adapter.get_job(directory, "../escape")

    def test_rejects_missing_job(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                alicevision_adapter.get_job(directory, "0123456789ab")

    def test_completed_job_exposes_project_artifacts_with_project_prefix(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "project-123"
            job_id = "0123456789ab"
            output = project / "alicevision" / job_id / "output"
            output.mkdir(parents=True)
            job = output / "status.json"
            job.write_text(json.dumps({
                "job_id": job_id, "status": "completed",
                "artifact_file": "alicevision_scene.glb",
                "metadata_file": "alicevision_metadata.json",
            }), encoding="utf-8")
            (output / "photogrammetry.mg").write_text("{}", encoding="utf-8")
            job_dir = output.parent
            (job_dir / "meshroom.log").write_text("finished", encoding="utf-8")
            (job_dir / "meshroom_workspace.zip").write_bytes(b"zip")
            result = alicevision_adapter.get_job(project, job_id)
            base = f"/projects/project-123/alicevision/{job_id}"
            self.assertEqual(result["artifact_url"], base + "/output/alicevision_scene.glb")
            self.assertEqual(result["metadata_url"], base + "/output/alicevision_metadata.json")
            self.assertEqual(result["meshroom_project_url"], base + "/output/photogrammetry.mg")
            self.assertEqual(result["meshroom_log_url"], base + "/meshroom.log")
            self.assertEqual(result["meshroom_workspace_url"], base + "/meshroom_workspace.zip")


if __name__ == "__main__":
    unittest.main()
