#!/usr/bin/env python3
# AI-generated: Claude (Anthropic)
"""End-to-end tests: the real health agent client against a running PulseGuard service.

Every test starts the client exactly as an operator would (a separate process running
health_agent.py) and checks what it prints and what the service stored. Inputs are the recorded
readings in client/samples/, so the expected outcomes are fixed:

  web-01.csv        24 readings; CPU reading 18 is a spike (97), memory is steady
  web-02.csv        24 readings; CPU is steady, memory reading 16 is a spike (94)
  web-01-later.csv  5 more steady readings for web-01

Each run creates new client IDs, so the tests can be repeated against the same service and
database. Start the service first, then:

    python3 client/e2e/run_e2e.py --base-url http://localhost:8080
    python3 client/e2e/run_e2e.py --base-url https://<cloud-run-url> --report e2e-report.txt
"""

import argparse
import csv
import json
import platform
import socket
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

CLIENT_DIR = Path(__file__).resolve().parent.parent
AGENT = CLIENT_DIR / "health_agent.py"
SAMPLES = CLIENT_DIR / "samples"
BASE_URL = "http://localhost:8080"
TIMEOUT_SECONDS = 180


def agent_command(state_dir, *argv, base_url=None):
    return [sys.executable, str(AGENT)] + list(argv) + [
        "--base-url", base_url or BASE_URL, "--state-dir", str(state_dir)]


def agent(state_dir, *argv, base_url=None):
    """Runs one client command; returns (exit code, output)."""
    done = subprocess.run(agent_command(state_dir, *argv, base_url=base_url),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          timeout=TIMEOUT_SECONDS, check=False)
    return done.returncode, done.stdout


def agent_json(state_dir, *argv):
    code, output = agent(state_dir, *argv, "--json")
    if code != 0:
        raise AssertionError("client exited with %d:\n%s" % (code, output))
    return json.loads(output)


def column(file_name, metric):
    """The values of one metric in a sample file."""
    with (SAMPLES / file_name).open(newline="", encoding="utf-8") as handle:
        return [float(row[metric]) for row in csv.DictReader(handle)]


class EndToEndCase(unittest.TestCase):
    """Gives every test class its own machine-like state directory."""

    @classmethod
    def setUpClass(cls):
        cls._folders = []

    @classmethod
    def tearDownClass(cls):
        for folder in cls._folders:
            folder.cleanup()

    @classmethod
    def new_machine(cls):
        """A new empty state directory, standing in for a separate machine."""
        folder = tempfile.TemporaryDirectory()
        cls._folders.append(folder)
        return folder.name


class SingleServerWorkflow(EndToEndCase):
    """One server from first start to rule tuning; the tests run in order and build on
    each other, like an operator's session."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.machine = cls.new_machine()

    def timeline(self):
        return agent_json(self.machine, "timeline", "--server", "web-01")

    def test_1_run_registers_two_metrics_and_alerts_on_the_cpu_spike(self):
        """registerMetric + submitDataPoints: 24 readings, exactly one alert (cpu 97)."""
        code, output = agent(self.machine, "run", "--server", "web-01", "--source",
                             "file:%s" % (SAMPLES / "web-01.csv"), "--interval", "0.05")
        self.assertEqual(code, 0, output)
        self.assertEqual(output.count("Registered "), 2, output)
        self.assertEqual(output.count("ANOMALY"), 1, output)
        self.assertIn("cpu_percent=97 ANOMALY", output)
        self.assertIn("24 readings taken, 48 values delivered, 1 flagged as anomalies, 0 not "
                      "delivered", output)
        alerts = (Path(self.machine) / "web-01-alerts.log").read_text().splitlines()
        self.assertEqual(len(alerts), 1, alerts)
        self.assertIn(" web-01 cpu_percent value=97 ", alerts[0])

    def test_2_timeline_shows_exactly_that_anomaly(self):
        """queryAnomalies: one CPU anomaly with value 97 and a z-score above 3; none for
        memory."""
        report = self.timeline()
        self.assertEqual(report["cpu_percent"]["total"], 1)
        anomaly = report["cpu_percent"]["anomalies"][0]
        self.assertEqual(anomaly["value"], 97.0)
        self.assertEqual(anomaly["method"], "ZSCORE")
        self.assertGreater(anomaly["score"], 3.0)
        self.assertLess(anomaly["expectedHigh"], 97.0)
        self.assertEqual(report["mem_percent"]["total"], 0)
        self.assertEqual(report["mem_percent"]["anomalies"], [])

    def test_3_summary_matches_the_readings_that_were_sent(self):
        """getMetricSummary: count 24, one anomaly, min 27, max 97 and the mean of the file."""
        report = agent_json(self.machine, "summary", "--server", "web-01", "--bucket", "hour")
        values = column("web-01.csv", "cpu_percent")
        overall = report["cpu_percent"]["overall"]
        self.assertEqual(overall["count"], 24)
        self.assertEqual(overall["anomalies"], 1)
        self.assertEqual(overall["min"], 27.0)
        self.assertEqual(overall["max"], 97.0)
        self.assertAlmostEqual(overall["mean"], sum(values) / len(values), places=6)
        self.assertAlmostEqual(overall["anomalyRate"], 1 / 24, places=6)
        self.assertEqual(report["cpu_percent"]["bucket"], "hour")
        buckets = report["cpu_percent"]["buckets"]
        self.assertIn(len(buckets), (1, 2))  # two only if the run crossed a full hour
        self.assertEqual(sum(bucket["stats"]["count"] for bucket in buckets), 24)
        self.assertEqual(report["mem_percent"]["overall"]["anomalies"], 0)

    def test_4_dry_run_reports_the_effect_and_changes_nothing(self):
        """updateDetectionRule (dry run): THRESHOLD upperBound=35 would flag the 8 readings
        above 35 instead of 1; the stored anomalies stay as they were."""
        above = [value for value in column("web-01.csv", "cpu_percent") if value > 35]
        self.assertEqual(len(above), 8)
        response = agent_json(self.machine, "tune", "--server", "web-01", "--metric",
                              "cpu_percent", "--method", "THRESHOLD", "--param",
                              "upperBound=35")
        self.assertFalse(response["applied"])
        self.assertEqual(response["replayedPoints"], 24)
        self.assertEqual(response["totalPoints"], 24)
        self.assertEqual(response["previousAnomalyCount"], 1)
        self.assertEqual(response["newAnomalyCount"], 8)
        self.assertEqual(response["changedPointCount"], 7)
        self.assertEqual(sorted(point["value"] for point in response["changedPoints"]),
                         sorted(value for value in above if value != 97.0))
        self.assertEqual(self.timeline()["cpu_percent"]["total"], 1)

    def test_5_applying_the_rule_replaces_the_recorded_anomalies(self):
        """updateDetectionRule (apply): afterwards queryAnomalies returns the 8 readings
        above 35, all judged by THRESHOLD."""
        code, output = agent(self.machine, "tune", "--server", "web-01", "--metric",
                             "cpu_percent", "--method", "THRESHOLD", "--param", "upperBound=35",
                             "--apply")
        self.assertEqual(code, 0, output)
        self.assertIn("Applied rule for web-01 / cpu_percent", output)
        self.assertIn("anomalies 1 -> 8; 7 readings change", output)
        anomalies = self.timeline()["cpu_percent"]
        self.assertEqual(anomalies["total"], 8)
        self.assertEqual(sorted(a["value"] for a in anomalies["anomalies"]),
                         [36.0, 36.0, 36.0, 37.0, 38.0, 38.0, 39.0, 97.0])
        self.assertEqual({a["method"] for a in anomalies["anomalies"]}, {"THRESHOLD"})
        self.assertEqual({a["expectedHigh"] for a in anomalies["anomalies"]}, {35.0})

    def test_6_restart_reuses_the_metrics_and_the_service_kept_the_data(self):
        """Second run of the same installation: no new registration, 5 more readings judged
        by the new rule (35 is not above the bound of 35), and the summary counts 24 + 5."""
        code, output = agent(self.machine, "run", "--server", "web-01", "--source",
                             "file:%s" % (SAMPLES / "web-01-later.csv"), "--interval", "0.05")
        self.assertEqual(code, 0, output)
        self.assertEqual(output.count("Using metric"), 2, output)
        self.assertNotIn("Registered", output)
        self.assertIn("5 readings taken, 10 values delivered, 0 flagged as anomalies", output)
        report = agent_json(self.machine, "summary", "--server", "web-01")
        self.assertEqual(report["cpu_percent"]["overall"]["count"], 29)
        self.assertEqual(report["cpu_percent"]["overall"]["anomalies"], 8)
        self.assertEqual(report["mem_percent"]["overall"]["count"], 29)

    def test_7_invalid_rule_is_rejected_by_the_service_and_reported(self):
        """updateDetectionRule with EWMA alpha=2: the service answers 400 and the client
        exits with code 1 and shows the service's message."""
        code, output = agent(self.machine, "tune", "--server", "web-01", "--metric",
                             "mem_percent", "--method", "EWMA", "--param", "alpha=2")
        self.assertEqual(code, 1, output)
        self.assertIn("400 Bad Request", output)
        self.assertIn("alpha", output)


class TwoInstancesAtTheSameTime(EndToEndCase):
    """Several client instances on different machines talking to the service at once."""

    def start(self, machine, server, sample):
        return subprocess.Popen(
            agent_command(machine, "run", "--server", server, "--source",
                          "file:%s" % (SAMPLES / sample), "--interval", "0.1"),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def run_together(self, *instances):
        processes = [self.start(*instance) for instance in instances]
        outputs = [process.communicate(timeout=TIMEOUT_SECONDS)[0] for process in processes]
        for process, output in zip(processes, outputs):
            self.assertEqual(process.returncode, 0, output)
        return outputs

    def test_each_instance_only_sees_its_own_data(self):
        """web-01 and web-02 run concurrently: web-01 ends with one CPU anomaly, web-02 with
        one memory anomaly, and web-02 gets 404 for web-01's metric ID."""
        first, second = self.new_machine(), self.new_machine()
        self.run_together((first, "web-01", "web-01.csv"), (second, "web-02", "web-02.csv"))

        id_one = agent_json(first, "info", "--server", "web-01")["clientId"]
        id_two = agent_json(second, "info", "--server", "web-02")["clientId"]
        self.assertNotEqual(id_one, id_two)

        one = agent_json(first, "timeline", "--server", "web-01")
        two = agent_json(second, "timeline", "--server", "web-02")
        self.assertEqual((one["cpu_percent"]["total"], one["mem_percent"]["total"]), (1, 0))
        self.assertEqual((two["cpu_percent"]["total"], two["mem_percent"]["total"]), (0, 1))
        self.assertEqual(one["cpu_percent"]["anomalies"][0]["value"], 97.0)
        self.assertEqual(two["mem_percent"]["anomalies"][0]["value"], 94.0)

        foreign = str(one["cpu_percent"]["metricId"])
        for command in ("timeline", "summary"):
            code, output = agent(second, command, "--server", "web-02", "--metric-id", foreign)
            self.assertEqual(code, 1, output)
            self.assertIn("404 Not Found", output)
        code, output = agent(second, "tune", "--server", "web-02", "--metric-id", foreign,
                             "--method", "THRESHOLD", "--param", "upperBound=1", "--apply")
        self.assertEqual(code, 1, output)
        self.assertIn("404 Not Found", output)
        self.assertEqual(agent_json(first, "timeline", "--server", "web-01")
                         ["cpu_percent"]["total"], 1)

    def test_same_server_name_on_two_machines_is_still_two_instances(self):
        """Two installations that both call themselves web-01 get different client IDs and
        separate metrics; each one's summary counts only its own 24 readings."""
        first, second = self.new_machine(), self.new_machine()
        self.run_together((first, "web-01", "web-01.csv"), (second, "web-01", "web-02.csv"))
        one = agent_json(first, "info", "--server", "web-01")
        two = agent_json(second, "info", "--server", "web-01")
        self.assertNotEqual(one["clientId"], two["clientId"])
        metrics_one = one["services"][BASE_URL]["metrics"]
        metrics_two = two["services"][BASE_URL]["metrics"]
        self.assertFalse(set(metrics_one.values()) & set(metrics_two.values()))
        for machine, peak in ((first, 97.0), (second, 30.0)):
            overall = agent_json(machine, "summary", "--server", "web-01")["cpu_percent"][
                "overall"]
            self.assertEqual(overall["count"], 24)
            self.assertEqual(overall["max"], peak)


class ServiceProblems(EndToEndCase):
    """What the client does when the service cannot be reached."""

    def test_unreachable_service_is_reported_with_exit_code_3(self):
        """run against a port where nothing listens: exit code 3 and a clear message."""
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            dead = "http://127.0.0.1:%d" % probe.getsockname()[1]
        code, output = agent(self.new_machine(), "run", "--server", "web-01", "--source",
                             "file:%s" % (SAMPLES / "web-01.csv"), "--interval", "0",
                             base_url=dead)
        self.assertEqual(code, 3, output)
        self.assertIn("Cannot reach the service at %s" % dead, output)


class ReportingResult(unittest.TextTestResult):
    """Remembers every outcome so a plain-text report can be written."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcomes = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.outcomes.append(("PASS", test))

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.outcomes.append(("FAIL", test))

    def addError(self, test, err):
        super().addError(test, err)
        self.outcomes.append(("ERROR", test))


def write_report(path, result):
    lines = ["PulseGuard end-to-end test report",
             "Date (UTC): %s" % datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
             "Service: %s" % BASE_URL,
             "Client: health_agent.py, Python %s on %s"
             % (platform.python_version(), platform.system()),
             ""]
    for outcome, test in result.outcomes:
        summary = " ".join((getattr(test, "_testMethodDoc", None) or "").split())
        lines.append("%-5s %s" % (outcome, test.id().split(".", 1)[-1]))
        if summary:
            lines.append("      %s" % summary)
    lines += ["", "Tests run: %d, failures: %d, errors: %d"
              % (result.testsRun, len(result.failures), len(result.errors))]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    global BASE_URL  # pylint: disable=global-statement
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default=BASE_URL, help="URL of the running service")
    parser.add_argument("--report", help="also write a plain-text report to this file")
    args = parser.parse_args(argv)
    BASE_URL = args.base_url.rstrip("/")
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2, resultclass=ReportingResult)
    result = runner.run(suite)
    if args.report:
        write_report(args.report, result)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
