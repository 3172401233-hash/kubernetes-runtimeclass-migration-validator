"""Tests for volume-type / volume-mode compatibility with RuntimeClass handlers."""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from kata_migration import build_scenario  # noqa: E402
from kata_migration.validator import MigrationValidator  # noqa: E402
from tests.factory import (  # noqa: E402
    KATA_RC,
    KATA_LITE_RC,
    RUNC_RC,
    get_pod,
    kata_node,
    make_pod,
    scenario,
    validate,
    volume,
    volume_spec,
)


def blocking_codes(pod_report):
    return {
        check.code
        for finding in pod_report.volume_findings
        for check in finding.checks
        if check.severity == "blocking"
    }


class TestVolumeCompatibility(unittest.TestCase):
    def test_kubernetes_native_volumes_are_compatible(self):
        data = scenario(
            nodes=[kata_node("kata-1")],
            pods=[
                make_pod(
                    "native",
                    scheduled_node="kata-1",
                    volumes=[
                        volume("empty", "emptyDir"),
                        volume("cm", "configMap"),
                        volume("sec", "secret"),
                        volume("proj", "projected"),
                        volume("down", "downwardAPI"),
                        volume("csi-vol", "csi"),
                    ],
                )
            ],
        )
        report = validate(data)
        pod = get_pod(report, "default/native")
        self.assertFalse(pod.volume_blocked)
        self.assertEqual(blocking_codes(pod), set())
        self.assertEqual(pod.migration_phase, "healthy_kata")

    def test_host_path_requires_shared_fs_capability(self):
        lite_classes = [RUNC_RC, KATA_LITE_RC]
        data = scenario(
            target="kata-lite",
            runtime_classes=lite_classes,
            nodes=[
                {
                    "name": "lite-1",
                    "features": ["cpu.vmx", "device.kvm", "runtime.kata-lite"],
                    "handlers": ["runc", "kata-lite"],
                    "labels": {},
                    "taints": [],
                    "unschedulable": False,
                    "upgrade_state": "ready",
                }
            ],
            pods=[make_pod("hp", runtime_class="kata-lite",
                           scheduled_node="lite-1",
                           volumes=[volume("logs", "hostPath")])],
        )
        report = validate(data)
        pod = get_pod(report, "default/hp")
        self.assertTrue(pod.volume_blocked)
        self.assertIn("VOLUME_CAPABILITY_MISSING", blocking_codes(pod))
        self.assertEqual(pod.migration_phase, "blocked_volume")
        self.assertTrue(any(item.pod == "default/hp" for item in report.blocked_pods))

        # The same hostPath is allowed once the handler declares shared_fs.
        full_rc = dict(KATA_LITE_RC)
        full_rc["capabilities"] = ["kvm", "block_volume", "shared_fs"]
        data_ok = scenario(
            target="kata-lite",
            runtime_classes=[RUNC_RC, full_rc],
            nodes=data["nodes"],
            pods=data["pods"],
        )
        report_ok = validate(data_ok)
        pod_ok = get_pod(report_ok, "default/hp")
        self.assertFalse(pod_ok.volume_blocked)
        self.assertEqual(pod_ok.migration_phase, "healthy_kata")

    def test_in_tree_and_flex_volume_types_are_rejected(self):
        data = scenario(
            nodes=[kata_node("kata-1")],
            pods=[
                make_pod("flex", scheduled_node="kata-1",
                         volumes=[volume("f", "flexVolume")]),
                make_pod("ebs", runtime_class="runc",
                         volumes=[volume("e", "awsElasticBlockStore")]),
                make_pod("gce", scheduled_node="kata-1",
                         volumes=[volume("g", "gcePersistentDisk")]),
            ],
        )
        report = validate(data)
        flex = get_pod(report, "default/flex")
        ebs = get_pod(report, "default/ebs")
        gce = get_pod(report, "default/gce")
        self.assertIn("VOLUME_TYPE_UNSUPPORTED", blocking_codes(flex))
        self.assertIn("VOLUME_TYPE_UNSUPPORTED", blocking_codes(ebs))
        self.assertIn("VOLUME_TYPE_UNSUPPORTED", blocking_codes(gce))
        self.assertEqual(flex.migration_phase, "blocked_volume")
        # Old runc pod with an incompatible target volume is blocked from
        # migration but is not an erroneous schedule (it still runs runc).
        self.assertEqual(ebs.migration_phase, "blocked_volume")
        self.assertEqual(report.erroneous_schedules, [])

    def test_block_mode_requires_block_volume_capability(self):
        no_block_rc = {
            "name": "kata-noblock",
            "handler": "kata-noblock",
            "runtime_kind": "kata",
            "required_features": ["cpu.vmx", "device.kvm", "runtime.kata-noblock"],
            "capabilities": ["kvm", "shared_fs"],
        }
        data = scenario(
            target="kata-noblock",
            runtime_classes=[RUNC_RC, no_block_rc],
            nodes=[
                {
                    "name": "noblock-1",
                    "features": ["cpu.vmx", "device.kvm", "runtime.kata-noblock"],
                    "handlers": ["runc", "kata-noblock"],
                    "labels": {}, "taints": [],
                    "unschedulable": False, "upgrade_state": "ready",
                }
            ],
            pods=[make_pod("blk", runtime_class="kata-noblock",
                           scheduled_node="noblock-1",
                           volumes=[volume("disk", "csi", mode="Block")])],
        )
        report = validate(data)
        pod = get_pod(report, "default/blk")
        self.assertIn("VOLUME_BLOCK_MODE_UNSUPPORTED", blocking_codes(pod))

        full_rc = dict(no_block_rc)
        full_rc["capabilities"] = ["kvm", "block_volume", "shared_fs"]
        report_ok = validate(scenario(
            target="kata-noblock",
            runtime_classes=[RUNC_RC, full_rc],
            nodes=data["nodes"],
            pods=data["pods"],
        ))
        self.assertFalse(get_pod(report_ok, "default/blk").volume_blocked)

    def test_pvc_reference_resolves_backend_type_and_mode(self):
        data = scenario(
            nodes=[kata_node("kata-1")],
            volumes=[volume_spec("block-pv", "csi", mode="Block")],
            pods=[
                make_pod(
                    "pvc-block",
                    scheduled_node="kata-1",
                    volumes=[volume("data", "persistentVolumeClaim", ref="block-pv")],
                )
            ],
        )
        # Default kata-qemu has block_volume, so resolved Block CSI is fine.
        report = validate(data)
        pod = get_pod(report, "default/pvc-block")
        self.assertFalse(pod.volume_blocked)
        finding = pod.volume_findings[0]
        self.assertEqual(finding.volume_type, "csi")
        self.assertEqual(finding.resolved_volume, "block-pv")

        # A missing catalog reference is a blocking data error.
        missing = scenario(
            nodes=[kata_node("kata-1")],
            pods=[
                make_pod(
                    "dangling",
                    scheduled_node="kata-1",
                    volumes=[volume("data", "persistentVolumeClaim", ref="no-such-pv")],
                )
            ],
        )
        report_missing = validate(missing)
        dangling = get_pod(report_missing, "default/dangling")
        self.assertIn("VOLUME_REFERENCE_MISSING", blocking_codes(dangling))
        self.assertTrue(dangling.volume_blocked)

    def test_runc_handler_is_permissive_about_volume_types(self):
        data = scenario(
            nodes=[kata_node("kata-1")],
            pods=[make_pod("flex-old", runtime_class="runc",
                           volumes=[volume("f", "flexVolume")])],
        )
        scenario_obj = build_scenario(data)
        validator = MigrationValidator(scenario_obj)
        pod = scenario_obj.pods[0]
        findings, blocked = validator.evaluate_volumes(pod, validator.fallback_rc)
        self.assertFalse(blocked)
        self.assertEqual(findings[0].checks, [])

    def test_explicit_handler_rule_overrides_catalog(self):
        strict_rc = dict(KATA_RC)
        strict_rc["volume_rules"] = {
            "emptyDir": {"supported": False, "reason": "测试策略禁止 emptyDir"}
        }
        data = scenario(
            runtime_classes=[RUNC_RC, strict_rc],
            nodes=[kata_node("kata-1")],
            pods=[make_pod("strict", scheduled_node="kata-1",
                           volumes=[volume("e", "emptyDir")])],
        )
        report = validate(data)
        pod = get_pod(report, "default/strict")
        self.assertIn("VOLUME_TYPE_UNSUPPORTED", blocking_codes(pod))
        message = " ".join(c.message for f in pod.volume_findings for c in f.checks)
        self.assertIn("测试策略禁止 emptyDir", message)


if __name__ == "__main__":
    unittest.main()
