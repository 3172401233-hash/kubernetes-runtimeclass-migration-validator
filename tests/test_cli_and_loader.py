"""CLI, JSON loader and directory-layout tests."""

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from kata_migration.cli import main  # noqa: E402
from kata_migration import validate_scenario  # noqa: E402
from kata_migration.scenario import (  # noqa: E402
    build_scenario,
    load_scenario,
    load_scenario_from_dir,
)
from kata_migration.models import ScenarioError  # noqa: E402

EXAMPLE = os.path.join(REPO_ROOT, "examples", "scenario.json")


class TestCli(unittest.TestCase):
    def test_cli_text_output(self):
        stdout = []
        with contextlib.redirect_stdout(
                _ListWriter(stdout)):
            exit_code = main([EXAMPLE])
        self.assertEqual(exit_code, 0)
        text = "".join(stdout)
        self.assertIn("迁移校验报告", text)
        self.assertIn("恢复顺序", text)
        self.assertIn("不连接 Kubernetes", text)
        self.assertIn("default/web-misplaced", text)

    def test_cli_json_stdout(self):
        stdout = []
        with contextlib.redirect_stdout(_ListWriter(stdout)):
            exit_code = main([EXAMPLE, "--format", "json"])
        self.assertEqual(exit_code, 0)
        payload = json.loads("".join(stdout))
        self.assertEqual(payload["target_runtime_class"], "kata-qemu")
        self.assertGreater(len(payload["recovery_order"]), 0)

    def test_cli_writes_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "report.json")
            stdout = []
            with contextlib.redirect_stdout(_ListWriter(stdout)):
                exit_code = main([EXAMPLE, "--json", out_path])
            self.assertEqual(exit_code, 0)
            with open(out_path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            self.assertEqual(len(payload["pods"]), 9)

    def test_cli_missing_file_returns_error(self):
        stderr = []
        with contextlib.redirect_stderr(_ListWriter(stderr)):
            exit_code = main([os.path.join(REPO_ROOT, "examples", "does-not-exist.json")])
        self.assertEqual(exit_code, 2)
        self.assertIn("不存在", "".join(stderr))

    def test_module_entrypoint_subprocess(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = REPO_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        result = subprocess.run(
            [sys.executable, "-m", "kata_migration", EXAMPLE],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        output = result.stdout.decode("utf-8")
        self.assertIn("Runc -> Kata", output)
        self.assertIn("rollback_pod", output)
        self.assertIn("node-partial-3", output)


class TestLoader(unittest.TestCase):
    def test_malformed_json_raises_scenario_error(self):
        with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False, encoding="utf-8") as handle:
            handle.write("{not valid json")
            path = handle.name
        try:
            with self.assertRaises(ScenarioError):
                load_scenario(path)
        finally:
            os.unlink(path)

    def test_missing_target_raises(self):
        with self.assertRaises(ScenarioError):
            build_scenario({"nodes": [], "pods": []})

    def test_target_without_runtime_class_definition_raises(self):
        with self.assertRaises(ScenarioError):
            build_scenario({
                "target_runtime_class": "kata-unknown",
                "runtime_classes": [{"name": "runc", "handler": "runc"}],
                "nodes": [{"name": "n1"}],
                "pods": [{"name": "p1"}],
            })

    def test_runtime_classes_dict_uses_key_as_name(self):
        scenario = build_scenario({
            "target_runtime_class": "kata-qemu",
            "runtime_classes": {
                "runc": {"handler": "runc", "runtime_kind": "runc"},
                "kata-qemu": {
                    "handler": "kata-qemu",
                    "required_features": ["cpu.vmx"],
                    "capabilities": ["block_volume"],
                },
            },
            "nodes": [{"name": "n1", "features": ["cpu.vmx"],
                       "handlers": ["runc", "kata-qemu"]}],
            "pods": [{"name": "p1", "runtime_class": "kata-qemu",
                      "scheduled_node": "n1"}],
        })
        self.assertEqual(set(scenario.runtime_classes), {"runc", "kata-qemu"})
        report = validate_scenario(scenario)
        self.assertEqual(report.pods[0].migration_phase, "healthy_kata")

    def test_directory_layout_loader(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "runtime_classes.json"), "w",
                      encoding="utf-8") as handle:
                json.dump([
                    {"name": "runc", "handler": "runc", "runtime_kind": "runc"},
                    {"name": "kata-qemu", "handler": "kata-qemu",
                     "required_features": ["cpu.vmx"], "capabilities": ["block_volume"]},
                ], handle)
            with open(os.path.join(tmp, "nodes.json"), "w", encoding="utf-8") as handle:
                json.dump([
                    {"name": "n1", "features": ["cpu.vmx"],
                     "handlers": ["runc", "kata-qemu"]},
                ], handle)
            with open(os.path.join(tmp, "pods.json"), "w", encoding="utf-8") as handle:
                json.dump([{"name": "p1", "runtime_class": "kata-qemu",
                            "scheduled_node": "n1"}], handle)
            with open(os.path.join(tmp, "scheduling.json"), "w",
                      encoding="utf-8") as handle:
                json.dump([], handle)
            with open(os.path.join(tmp, "events.json"), "w", encoding="utf-8") as handle:
                json.dump([], handle)
            with open(os.path.join(tmp, "options.json"), "w", encoding="utf-8") as handle:
                json.dump({"target_runtime_class": "kata-qemu"}, handle)
            scenario = load_scenario_from_dir(tmp)
            self.assertEqual(scenario.target_runtime_class, "kata-qemu")
            self.assertEqual(list(scenario.nodes), ["n1"])
            self.assertEqual(scenario.pods[0].name, "p1")


class _ListWriter:
    """Minimal file-like object collecting written strings."""

    def __init__(self, sink):
        self.sink = sink

    def write(self, text):
        self.sink.append(text)
        return len(text)

    def flush(self):
        pass


if __name__ == "__main__":
    unittest.main()
