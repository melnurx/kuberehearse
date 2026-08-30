import unittest

from kuberehearse.rehearsal_profile import PROMETHEUS_2_TO_3, profile_for


class RehearsalProfileTests(unittest.TestCase):
    def test_exact_supported_boundary_maps_to_profile(self) -> None:
        profile = profile_for("prometheus", "25.30.0", "26.0.0")

        self.assertEqual(profile, PROMETHEUS_2_TO_3)
        self.assertEqual(profile.impact_dict()["fromVersion"], "2.55.1")
        self.assertEqual(profile.impact_dict()["toVersion"], "3.0.0")
        self.assertEqual(profile.behaviour_metric, "up")

    def test_unknown_boundary_is_never_guessed(self) -> None:
        self.assertIsNone(profile_for("prometheus", "26.0.0", "27.0.0"))
        self.assertIsNone(profile_for("another-package", "25.30.0", "26.0.0"))


if __name__ == "__main__":
    unittest.main()
