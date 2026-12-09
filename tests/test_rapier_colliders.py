import unittest
import rapier_colliders

class RapierColliderTests(unittest.TestCase):
    def test_status_reports_optional_coacd_engine(self):
        result=rapier_colliders.status()
        self.assertIn("available",result)
        self.assertEqual(result["engine"],"CoACD")
        self.assertEqual(result["limits"]["max_hulls"],64)
    def test_rejects_excessive_hull_count(self):
        with self.assertRaises(ValueError): rapier_colliders.validate_options(65,0.05)
    def test_rejects_invalid_threshold(self):
        with self.assertRaises(ValueError): rapier_colliders.validate_options(8,0.5)
    def test_accepts_bounded_options(self):
        self.assertEqual(rapier_colliders.validate_options(12,0.04),(12,0.04))

if __name__=="__main__": unittest.main()
