"""End-to-end checks on the shipped examples/scenario.json."""

import json
import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from kata_migration import load_scenario, validate_scenario  # noqa: E402

EXAMPLE = os.path.join(REPO_ROOT, "examples", "scenario.json")


class TestExampleScenario(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = load_scenario(EXAMPLE)
        cls.report = validate_scenario(cls.scenario)

    def test_scenario_loads_all_six_input_domains(self):
        self.assertEqual(self.scenario.target_runtime_class, "kata-qemu")
        self.assertIn("kata-qemu", self.scenario.runtime_classes)
        self.assertGreaterEqual(len(self.scenario.nodes), 6)
        self.assertGreaterEqual(len(self.scenario.pods), 9)
        self.assertGreaterEqual(len(self.scenario.volumes), 2)
        self.assertGreaterEqual(len(self.scenario.scheduling), 9)
        self.assertGreaterEqual(len(self.scenario.events), 8)

    def test_phase_distribution(self):
        phases = self.report.summary["phases"]
        self.assertEqual(phases["healthy_kata"], 2)
        self.assertEqual(phases["erroneous_schedule"], 1)
        self.assertEqual(phases["rollback_required"], 1)
        self.assertEqual(phases["blocked_volume"], 2)
        self.assertEqual(phases["ready_to_migrate"], 2)
        self.assertEqual(phases["waiting_node_upgrade"], 1)

    def test_erroneous_schedules_include_all_kata_pods_on_bad_nodes(self):
        keys = {item.pod for item in self.report.erroneous_schedules}
        self.assertEqual(keys, {
            "default/web-misplaced",
            "default/flex-stuck",
        })
        misplaced = next(
            item for item in self.report.erroneous_schedules
            if item.pod == "default/web-misplaced"
        )
        self.assertEqual(misplaced.node, "node-runc-4")
        self.assertEqual(misplaced.alternative_nodes,
                         ["node-kata-1", "node-kata-2"])

    def test_blocked_pods_and_rollback_candidates(self):
        blocked_keys = {item.pod for item in self.report.blocked_pods}
        self.assertEqual(blocked_keys, {
            "default/cache-rollback",
            "default/flex-stuck",
            "default/old-ebs",
            "default/rolling-job",
        })
        self.assertEqual(self.report.rollback_candidates, [
            "default/cache-rollback",
            "default/flex-stuck",
        ])

    def test_recovery_order_stages_and_sequence(self):
        actions = self.report.recovery_order
        self.assertEqual(len(actions), 11)
        stages = [action.stage for action in actions]
        self.assertEqual(stages, sorted(stages))
        self.assertEqual([action.sequence for action in actions],
                         list(range(1, len(actions) + 1)))
        self.assertEqual([action.id for action in actions],
                         ["A%03d" % i for i in range(1, len(actions) + 1)])

        by_sequence = {action.sequence: action for action in actions}
        self.assertEqual(by_sequence[1].action, "rollback_pod")
        self.assertEqual(by_sequence[1].target, "default/cache-rollback")
        self.assertEqual(by_sequence[2].action, "rollback_pod")
        self.assertEqual(by_sequence[2].target, "default/flex-stuck")
        self.assertEqual(by_sequence[3].action, "reschedule_pod")
        self.assertEqual(by_sequence[3].target, "default/web-misplaced")
        self.assertEqual(by_sequence[4].action, "fix_volume")
        self.assertEqual(by_sequence[5].action, "fix_volume")
        node_actions = [a for a in actions if a.stage == 4]
        self.assertEqual([a.action for a in node_actions],
                         ["upgrade_node", "upgrade_node", "exclude_node"])
        self.assertEqual([a.target for a in node_actions],
                         ["node-partial-3", "node-upgrading-5", "node-runc-4"])
        migrate = [a for a in actions if a.action == "migrate_pod"]
        self.assertEqual([a.target for a in migrate], [
            "default/block-db",
            "default/legacy-api",
            "default/rolling-job",
        ])

    def test_migration_depends_on_node_upgrade_actions(self):
        rolling = next(
            a for a in self.report.recovery_order
            if a.action == "migrate_pod" and a.target == "default/rolling-job"
        )
        self.assertEqual(len(rolling.depends_on), 2)
        id_to_action = {a.id: a for a in self.report.recovery_order}
        for dep_id in rolling.depends_on:
            self.assertIn(dep_id, id_to_action)
            self.assertEqual(id_to_action[dep_id].action, "upgrade_node")
            self.assertLess(id_to_action[dep_id].sequence, rolling.sequence)
        dep_targets = {id_to_action[d].target for d in rolling.depends_on}
        self.assertEqual(dep_targets, {"node-partial-3", "node-upgrading-5"})

    def test_report_json_is_serializable_and_declares_offline_mode(self):
        payload = json.loads(self.report.to_json())
        self.assertFalse(payload["connects_to_kubernetes"])
        self.assertEqual(payload["mode"], "offline-static-analysis")
        self.assertEqual(payload["target_runtime_class"], "kata-qemu")
        # Round-trip through JSON keeps the recovery order intact.
        self.assertEqual(
            len(payload["recovery_order"]),
            len(self.report.recovery_order),
        )

    def test_taint_toleration_pod_has_only_dedicated_node(self):
        gpu = next(p for p in self.report.pods if p.name == "gpu-taint")
        self.assertEqual(gpu.migration_phase, "healthy_kata")
        self.assertEqual(gpu.available_nodes, ["node-dedicated-6"])

    def test_event_driven_rollback_uses_kvm_signal(self):
        cache = next(p for p in self.report.pods if p.name == "cache-rollback")
        self.assertEqual(cache.migration_phase, "rollback_required")
        categories = {s.category for s in cache.failure_signals}
        self.assertIn("feature", categories)
        self.assertIn("sandbox", categories)


if __name__ == "__main__":
    unittest.main()
