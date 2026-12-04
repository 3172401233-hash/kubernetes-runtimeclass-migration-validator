"""Tests for event-driven rollback, no-alternative rollback and ordering."""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tests.factory import (  # noqa: E402
    action_for,
    actions_of_type,
    get_pod,
    kata_node,
    make_event,
    make_pod,
    runc_node,
    scenario,
    validate,
    volume,
)


class TestRollback(unittest.TestCase):
    def test_event_driven_rollback_on_statically_capable_node(self):
        events = [
            make_event(
                pod="default/rb-event",
                node="kata-1",
                reason="FailedCreatePodSandBox",
                message='Failed to create pod sandbox: kata-qemu: open /dev/kvm: permission denied',
                timestamp="2026-12-04T10:01:00+08:00",
            ),
            make_event(
                pod="default/rb-event",
                node="kata-1",
                reason="FailedCreatePodSandBox",
                message="qemu-system-x86_64: cannot access /dev/kvm: Operation not permitted",
                timestamp="2026-12-04T10:02:00+08:00",
            ),
        ]
        data = scenario(
            nodes=[kata_node("kata-1"), kata_node("kata-2")],
            pods=[make_pod("rb-event", critical=True, scheduled_node="kata-1")],
            events=events,
        )
        report = validate(data)
        pod = get_pod(report, "default/rb-event")
        self.assertEqual(pod.migration_phase, "rollback_required")
        self.assertEqual(len(pod.failure_signals), 2)
        self.assertTrue(
            any(s.category == "feature" for s in pod.failure_signals)
        )
        self.assertIn("default/rb-event", report.rollback_candidates)

        action = action_for(report, "rollback_pod", "default/rb-event")
        self.assertEqual(action.stage, 1)
        self.assertEqual(action.details["from_runtime_class"], "kata-qemu")
        self.assertEqual(action.details["to_runtime_class"], "runc")
        self.assertIn("kubectl", action.suggested_command)
        self.assertIn("rb-event", action.suggested_command)
        joined_steps = "\n".join(action.steps)
        self.assertIn("runtimeClassName", joined_steps)
        self.assertIn("runc", joined_steps)

    def test_normal_and_unrelated_warnings_do_not_trigger_rollback(self):
        events = [
            make_event(
                pod="default/healthy",
                reason="Started",
                message="Started container",
                event_type="Normal",
            ),
            make_event(
                pod="default/healthy",
                reason="FailedPullImage",
                message='Failed to pull image "example.com/app:v1": rpc error: '
                        "image not found",
            ),
        ]
        data = scenario(
            nodes=[kata_node("kata-1")],
            pods=[make_pod("healthy", scheduled_node="kata-1")],
            events=events,
        )
        report = validate(data)
        pod = get_pod(report, "default/healthy")
        self.assertEqual(pod.migration_phase, "healthy_kata")
        self.assertEqual(pod.failure_signals, [])
        self.assertEqual(actions_of_type(report, "rollback_pod"), [])

    def test_rollback_when_no_kata_alternative_exists(self):
        data = scenario(
            nodes=[runc_node("runc-only-1")],
            pods=[
                make_pod(
                    "rb-noalt",
                    phase="Pending",
                    scheduled_node="runc-only-1",
                    volumes=[volume("tmp", "emptyDir")],
                )
            ],
            events=[
                make_event(
                    pod="default/rb-noalt",
                    node="runc-only-1",
                    message='runtime handler "kata-qemu" not found',
                )
            ],
        )
        report = validate(data)
        pod = get_pod(report, "default/rb-noalt")
        self.assertEqual(pod.migration_phase, "rollback_required")
        rollback = action_for(report, "rollback_pod", "default/rb-noalt")
        self.assertEqual(rollback.details["fallback_nodes"], ["runc-only-1"])
        self.assertEqual(actions_of_type(report, "reschedule_pod"), [])

    def test_misplaced_with_alternative_reschedules_instead_of_rolling_back(self):
        data = scenario(
            nodes=[runc_node("bad-node"), kata_node("good-node")],
            pods=[make_pod("mis", scheduled_node="bad-node")],
        )
        report = validate(data)
        pod = get_pod(report, "default/mis")
        self.assertEqual(pod.migration_phase, "erroneous_schedule")
        self.assertIsNotNone(action_for(report, "reschedule_pod", "default/mis"))
        self.assertEqual(actions_of_type(report, "rollback_pod"), [])
        schedule_action = action_for(report, "reschedule_pod", "default/mis")
        self.assertEqual(schedule_action.stage, 2)
        self.assertEqual(schedule_action.details["candidate_nodes"], ["good-node"])

    def test_volume_blocked_kata_pod_gets_rollback_and_volume_fix(self):
        data = scenario(
            nodes=[runc_node("bad-node"), kata_node("good-node")],
            pods=[
                make_pod(
                    "vol-rb",
                    scheduled_node="bad-node",
                    volumes=[volume("plugin", "flexVolume")],
                )
            ],
        )
        report = validate(data)
        pod = get_pod(report, "default/vol-rb")
        self.assertEqual(pod.migration_phase, "blocked_volume")
        rollback = action_for(report, "rollback_pod", "default/vol-rb")
        fix = action_for(report, "fix_volume", "default/vol-rb")
        self.assertEqual(rollback.stage, 1)
        self.assertEqual(fix.stage, 3)
        self.assertLess(rollback.sequence, fix.sequence)
        self.assertIn("default/vol-rb", report.rollback_candidates)

    def test_rollback_actions_are_ordered_by_criticality_then_name(self):
        pods = [
            make_pod("zzz-critical", critical=True, scheduled_node="kata-1"),
            make_pod("aaa-normal", scheduled_node="kata-1"),
            make_pod("mmm-priority", priority=50, scheduled_node="kata-1"),
        ]
        events = []
        for name in ("zzz-critical", "aaa-normal", "mmm-priority"):
            events.append(make_event(
                pod="default/%s" % name,
                node="kata-1",
                message="/dev/kvm permission denied for kata sandbox",
            ))
        data = scenario(
            nodes=[kata_node("kata-1")],
            pods=pods,
            events=events,
        )
        report = validate(data)
        rollbacks = actions_of_type(report, "rollback_pod")
        targets = [action.target for action in rollbacks]
        self.assertEqual(
            targets,
            ["default/zzz-critical", "default/mmm-priority", "default/aaa-normal"],
        )
        # Stage ordering is globally non-decreasing by sequence.
        stages = [action.stage for action in report.recovery_order]
        self.assertEqual(stages, sorted(stages))
        sequences = [action.sequence for action in report.recovery_order]
        self.assertEqual(sequences, list(range(1, len(sequences) + 1)))
        # Every rollback precedes every later-stage action.
        last_rollback_seq = max(a.sequence for a in rollbacks)
        later = [a.sequence for a in report.recovery_order if a.stage > 1]
        if later:
            self.assertLess(last_rollback_seq, min(later))

    def test_rollback_action_contains_execution_guidance(self):
        data = scenario(
            nodes=[kata_node("kata-1")],
            pods=[make_pod("rb", scheduled_node="kata-1")],
            events=[make_event(pod="default/rb", message="kata failed: /dev/kvm")],
        )
        report = validate(data)
        action = action_for(report, "rollback_pod", "default/rb")
        self.assertTrue(action.steps)
        self.assertTrue(any("删除" in step or "重建" in step for step in action.steps))
        payload = report.to_dict()
        self.assertFalse(payload["connects_to_kubernetes"])


if __name__ == "__main__":
    unittest.main()
