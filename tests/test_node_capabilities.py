"""Tests for node feature / runtime-handler / scheduling-gate evaluation."""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tests.factory import (  # noqa: E402
    KATA_RC,
    get_node,
    get_pod,
    kata_node,
    make_pod,
    make_node,
    runc_node,
    scenario,
    validate,
)


class TestNodeCapabilities(unittest.TestCase):
    def test_fully_capable_node_passes_all_gates(self):
        data = scenario(
            nodes=[kata_node("kata-1")],
            pods=[make_pod("ok", scheduled_node="kata-1", volumes=[])],
        )
        report = validate(data)
        node = get_node(report, "kata-1")
        self.assertTrue(node.target_compatible)
        self.assertTrue(node.fallback_compatible)
        self.assertFalse(node.hardware_blockers)
        self.assertFalse(node.upgradeable)
        pod = get_pod(report, "default/ok")
        self.assertEqual(pod.migration_phase, "healthy_kata")
        self.assertEqual(pod.current_node_compatible, True)
        self.assertEqual(pod.available_nodes, ["kata-1"])

    def test_missing_feature_blocks_with_code(self):
        node = make_node(
            "feat-missing",
            features=["device.kvm", "runtime.kata-qemu"],
            handlers=["runc", "kata-qemu"],
        )
        data = scenario(
            nodes=[node],
            pods=[make_pod("p", scheduled_node="feat-missing")],
        )
        report = validate(data)
        node_report = get_node(report, "feat-missing")
        self.assertFalse(node_report.target_compatible)
        codes = {
            check.code
            for check in node_report.checks
            if check.severity == "blocking"
        }
        self.assertIn("NODE_FEATURE_MISSING", codes)
        missing_messages = " ".join(c.message for c in node_report.checks)
        self.assertIn("cpu.vmx", missing_messages)

    def test_registered_features_but_handler_missing_is_partial_upgrade(self):
        node = make_node(
            "partial-1",
            features=["cpu.vmx", "kernel.kvm", "device.kvm", "runtime.kata-qemu"],
            handlers=["runc"],
            upgrade_state="partial",
        )
        data = scenario(
            nodes=[node],
            pods=[make_pod("p", scheduled_node="partial-1")],
        )
        report = validate(data)
        node_report = get_node(report, "partial-1")
        self.assertFalse(node_report.target_compatible)
        codes = {check.code for check in node_report.checks}
        self.assertIn("RUNTIME_HANDLER_UNSUPPORTED", codes)
        self.assertTrue(node_report.upgradeable)
        self.assertTrue(node_report.projected_compatible)
        self.assertEqual(node_report.hardware_blockers, [])
        self.assertIn("handler:kata-qemu", node_report.software_gaps)

    def test_hardware_feature_gap_is_not_upgradeable(self):
        node = runc_node("bare-metal", features=["runtime.kata-qemu"])
        data = scenario(
            nodes=[node],
            pods=[make_pod("old", runtime_class="runc", scheduled_node="bare-metal")],
        )
        report = validate(data)
        node_report = get_node(report, "bare-metal")
        self.assertFalse(node_report.target_compatible)
        self.assertFalse(node_report.upgradeable)
        self.assertFalse(node_report.projected_compatible)
        self.assertIn("cpu.vmx", node_report.hardware_blockers)

    def test_cordoned_node_excluded_from_available_but_still_runs_bound_pod(self):
        ready = kata_node("kata-ready")
        cordoned = kata_node("kata-cordon", unschedulable=True, upgrade_state="upgrading")
        data = scenario(
            nodes=[ready, cordoned],
            pods=[make_pod("p", scheduled_node="kata-cordon")],
        )
        report = validate(data)
        cordon_report = get_node(report, "kata-cordon")
        self.assertTrue(cordon_report.target_compatible)
        self.assertTrue(any(c.code == "NODE_CORDONED" for c in cordon_report.checks))
        pod = get_pod(report, "default/p")
        self.assertNotIn("kata-cordon", pod.available_nodes)
        self.assertIn("kata-ready", pod.available_nodes)
        # The already-bound pod is not failed solely because of cordon.
        self.assertEqual(pod.migration_phase, "healthy_kata")
        self.assertIn("kata-cordon", pod.future_available_nodes)

    def test_node_selector_and_taints_filter_candidates(self):
        labeled = kata_node("zone-a", labels={"zone": "a"})
        tainted = kata_node(
            "tainted",
            labels={"zone": "c"},
            taints=[{"key": "dedicated", "value": "kata", "effect": "NoSchedule"}],
        )
        data = scenario(
            nodes=[labeled, tainted],
            pods=[
                make_pod("selector-pod", node_selector={"zone": "a"}),
                make_pod("untolerated"),
                make_pod(
                    "tolerated",
                    tolerations=[
                        {"key": "dedicated", "operator": "Equal",
                         "value": "kata", "effect": "NoSchedule"}
                    ],
                ),
                make_pod("bound-on-taint", scheduled_node="tainted"),
            ],
        )
        report = validate(data)
        self.assertEqual(get_pod(report, "default/selector-pod").available_nodes, ["zone-a"])
        untolerated = get_pod(report, "default/untolerated")
        self.assertEqual(untolerated.available_nodes, ["zone-a"])
        tolerated = get_pod(report, "default/tolerated")
        self.assertEqual(sorted(tolerated.available_nodes), ["tainted", "zone-a"])
        bound = get_pod(report, "default/bound-on-taint")
        self.assertEqual(bound.current_node, "tainted")
        self.assertTrue(
            any(c.code == "NODE_TAINT_UNTOLERATED" for c in bound.current_node_checks)
        )
        self.assertEqual(bound.available_nodes, ["zone-a"])

    def test_pod_scheduled_on_runc_only_node_is_erroneous_schedule(self):
        bad = runc_node("node-runc-4")
        good_one = kata_node("node-kata-1", labels={"zone": "a"})
        good_two = kata_node("node-kata-2", labels={"zone": "b"})
        data = scenario(
            nodes=[bad, good_one, good_two],
            pods=[make_pod("misplaced", scheduled_node="node-runc-4")],
        )
        report = validate(data)
        pod = get_pod(report, "default/misplaced")
        self.assertEqual(pod.migration_phase, "erroneous_schedule")
        self.assertEqual(pod.available_nodes, ["node-kata-1", "node-kata-2"])
        self.assertEqual(len(report.erroneous_schedules), 1)
        item = report.erroneous_schedules[0]
        self.assertEqual(item.node, "node-runc-4")
        self.assertEqual(item.pod, "default/misplaced")
        self.assertIn("RUNTIME_HANDLER_UNSUPPORTED", item.check_codes)
        self.assertIn("NODE_FEATURE_MISSING", item.check_codes)
        self.assertEqual(item.alternative_nodes, ["node-kata-1", "node-kata-2"])

    def test_scheduling_record_binding_without_pod_field(self):
        data = scenario(
            nodes=[kata_node("kata-1"), runc_node("runc-1")],
            pods=[make_pod("bound-via-record")],
            scheduling_records=[
                {"pod": "default/bound-via-record", "node": "runc-1"}
            ],
        )
        report = validate(data)
        pod = get_pod(report, "default/bound-via-record")
        self.assertEqual(pod.current_node, "runc-1")
        self.assertEqual(pod.migration_phase, "erroneous_schedule")

    def test_unknown_scheduled_node_is_reported_as_warning(self):
        data = scenario(
            nodes=[kata_node("kata-1")],
            pods=[make_pod("ghost", scheduled_node="gone-node")],
        )
        report = validate(data)
        self.assertTrue(any("gone-node" in warning for warning in report.warnings))
        pod = get_pod(report, "default/ghost")
        self.assertEqual(pod.migration_phase, "blocked_no_node")
        self.assertEqual(len(report.erroneous_schedules), 1)
        ghost_schedule = report.erroneous_schedules[0]
        self.assertEqual(ghost_schedule.node, "gone-node")
        self.assertIn("NODE_NOT_FOUND", ghost_schedule.check_codes)

    def test_custom_handler_requirements_are_data_driven(self):
        custom_rc = dict(KATA_RC)
        custom_rc["name"] = "kata-fc"
        custom_rc["handler"] = "kata-fc"
        custom_rc["required_features"] = ["cpu.vmx", "device.kvm", "runtime.kata-fc"]
        node_ok = make_node(
            "fc-node",
            features=["cpu.vmx", "device.kvm", "runtime.kata-fc"],
            handlers=["runc", "kata-fc"],
        )
        data = scenario(
            target="kata-fc",
            runtime_classes=[{"name": "runc", "handler": "runc",
                               "runtime_kind": "runc", "required_features": []},
                              custom_rc],
            nodes=[node_ok],
            pods=[make_pod("fc-pod", runtime_class="kata-fc",
                           scheduled_node="fc-node")],
        )
        report = validate(data)
        self.assertTrue(get_node(report, "fc-node").target_compatible)
        self.assertEqual(get_pod(report, "default/fc-pod").migration_phase,
                         "healthy_kata")


if __name__ == "__main__":
    unittest.main()
