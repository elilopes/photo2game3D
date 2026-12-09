import os
import unittest
from unittest.mock import patch

import grounding_sam2


class GroundingSam2AdapterTests(unittest.TestCase):
    def test_status_reports_missing_local_model_configuration(self):
        keys = [
            "PHOTO2GAME_GROUNDINGDINO_CONFIG",
            "PHOTO2GAME_GROUNDINGDINO_CHECKPOINT",
            "PHOTO2GAME_SAM2_CONFIG",
            "PHOTO2GAME_SAM2_CHECKPOINT",
        ]
        with patch.dict(os.environ, {key: "" for key in keys}, clear=False):
            status = grounding_sam2.status()
        self.assertFalse(status["available"])
        self.assertEqual(set(status["missing_configuration"]), set(keys))
        self.assertIn("install_hint", status)


if __name__ == "__main__":
    unittest.main()
