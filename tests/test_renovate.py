import json
from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
CHART_PATH = "demo/renovate-prometheus/Chart.yaml"


class RenovateFixtureTests(unittest.TestCase):
    def test_fixture_is_one_exact_prometheus_dependency(self) -> None:
        chart = yaml.safe_load((ROOT / CHART_PATH).read_text(encoding="utf-8"))

        self.assertEqual(chart["apiVersion"], "v2")
        self.assertEqual(chart["name"], "kuberehearse-renovate-demo")
        self.assertEqual(
            chart["dependencies"],
            [
                {
                    "name": "prometheus",
                    "version": "25.30.0",
                    "repository": "https://prometheus-community.github.io/helm-charts",
                }
            ],
        )

    def test_config_enables_only_the_deterministic_demo_update(self) -> None:
        config = json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))

        self.assertEqual(config["enabledManagers"], ["helmv3"])
        self.assertFalse(config["automerge"])
        self.assertFalse(config["dependencyDashboard"])
        self.assertFalse(config["dependencyDashboardApproval"])
        self.assertEqual(config["prCreation"], "immediate")
        self.assertEqual(len(config["packageRules"]), 2)
        deny, allow = config["packageRules"]
        self.assertEqual(deny["matchManagers"], ["helmv3"])
        self.assertFalse(deny["enabled"])
        self.assertEqual(allow["matchManagers"], ["helmv3"])
        self.assertEqual(allow["matchFileNames"], [CHART_PATH])
        self.assertEqual(allow["matchPackageNames"], ["prometheus"])
        self.assertEqual(allow["allowedVersions"], "26.0.0")
        self.assertEqual(allow["rangeStrategy"], "pin")
        self.assertTrue(allow["enabled"])


if __name__ == "__main__":
    unittest.main()
