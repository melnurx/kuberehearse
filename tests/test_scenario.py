from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from kuberehearse.scenario import ScenarioError, load_scenario


class ScenarioTests(unittest.TestCase):
    def test_loads_application_upgrade_scenario(self) -> None:
        scenario = load_scenario(Path("scenarios/app-upgrade.yaml"))

        self.assertEqual(scenario.name, "app-upgrade")
        self.assertEqual(scenario.baseline.image_tag, "0.1.0")
        self.assertEqual(scenario.upgrade.app_version, "0.2.0")
        self.assertEqual(len(scenario.checks), 5)
        self.assertEqual(scenario.deployments, ("kuberehearse-demo",))
        info_check = next(
            check for check in scenario.checks if check.name == "application-info"
        )
        self.assertEqual(info_check.expected_json("9.9.9")["version"], "9.9.9")

    def test_rejects_duplicate_check_names(self) -> None:
        content = Path("scenarios/app-upgrade.yaml").read_text(encoding="utf-8")
        content = content.replace("name: readiness", "name: liveness")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.yaml"
            path.write_text(content, encoding="utf-8")
            with self.assertRaisesRegex(ScenarioError, "names must be unique"):
                load_scenario(path)

    def test_loads_prometheus_upgrade_overrides_and_target(self) -> None:
        scenario = load_scenario(Path("scenarios/prometheus-2-to-3.yaml"))

        self.assertEqual(
            scenario.deployments,
            ("kuberehearse-demo", "kuberehearse-demo-prometheus"),
        )
        self.assertIn(
            ("prometheus.image.tag", "v2.55.1"),
            scenario.baseline.helm_values,
        )
        self.assertIn(
            ("prometheus.image.tag", "v3.0.0"),
            scenario.upgrade.helm_values,
        )
        target = next(check for check in scenario.checks if check.name == "legacy-target-up")
        self.assertEqual(target.service, "kuberehearse-demo-prometheus")
        self.assertEqual(target.port, 9090)
        self.assertEqual(target.eventually_seconds, 20)

    def test_candidate_futures_share_the_same_known_good_baseline(self) -> None:
        proposed = load_scenario(Path("scenarios/prometheus-2-to-3.yaml"))
        remediated = load_scenario(Path("scenarios/prometheus-2-to-3-fixed.yaml"))
        control = load_scenario(Path("scenarios/prometheus-control.yaml"))

        self.assertEqual(proposed.baseline, remediated.baseline)
        self.assertEqual(proposed.baseline, control.baseline)
        self.assertIn(
            ("prometheus.scrapePath", "/legacy-metrics"),
            remediated.baseline.helm_values,
        )
        self.assertIn(
            ("prometheus.scrapePath", "/legacy-metrics"),
            remediated.upgrade.helm_values,
        )
        self.assertIn(
            ("prometheus.fallbackScrapeProtocol", "PrometheusText0.0.4"),
            remediated.upgrade.helm_values,
        )


if __name__ == "__main__":
    unittest.main()
