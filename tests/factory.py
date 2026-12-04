"""Small scenario builders shared by the unittest modules.

The helpers only construct plain JSON-compatible dicts; tests run entirely
offline and never touch Kubernetes.
"""

import copy
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from kata_migration import build_scenario, validate_scenario  # noqa: E402


KATA_RC = {
    "name": "kata-qemu",
    "handler": "kata-qemu",
    "runtime_kind": "kata",
    "required_features": [
        "cpu.vmx",
        "kernel.kvm",
        "device.kvm",
        "runtime.kata-qemu",
    ],
    "capabilities": ["kvm", "block_volume", "shared_fs"],
}

KATA_LITE_RC = {
    "name": "kata-lite",
    "handler": "kata-lite",
    "runtime_kind": "kata",
    "required_features": ["cpu.vmx", "device.kvm", "runtime.kata-lite"],
    "capabilities": ["kvm", "block_volume"],
}

RUNC_RC = {
    "name": "runc",
    "handler": "runc",
    "runtime_kind": "runc",
    "required_features": [],
    "capabilities": ["block_volume", "shared_fs", "host_path"],
}


def make_node(
    name,
    features=None,
    handlers=None,
    labels=None,
    taints=None,
    unschedulable=False,
    upgrade_state="ready",
):
    return {
        "name": name,
        "features": list(features or []),
        "handlers": list(handlers or ["runc"]),
        "labels": dict(labels or {}),
        "taints": list(taints or []),
        "unschedulable": unschedulable,
        "upgrade_state": upgrade_state,
    }


def kata_node(name, **kwargs):
    kwargs.setdefault(
        "features",
        ["cpu.vmx", "kernel.kvm", "device.kvm", "runtime.kata-qemu"],
    )
    kwargs.setdefault("handlers", ["runc", "kata-qemu"])
    return make_node(name, **kwargs)


def runc_node(name, **kwargs):
    kwargs.setdefault("features", [])
    kwargs.setdefault("handlers", ["runc"])
    kwargs.setdefault("upgrade_state", "runc_only")
    return make_node(name, **kwargs)


def partial_node(name, **kwargs):
    kwargs.setdefault(
        "features", ["cpu.vmx", "kernel.kvm", "device.kvm"]
    )
    kwargs.setdefault("handlers", ["runc"])
    kwargs.setdefault("upgrade_state", "partial")
    return make_node(name, **kwargs)


def make_pod(
    name,
    runtime_class="kata-qemu",
    namespace="default",
    volumes=None,
    scheduled_node=None,
    node_selector=None,
    tolerations=None,
    critical=False,
    priority=0,
    phase="Running",
):
    pod = {
        "name": name,
        "namespace": namespace,
        "runtime_class": runtime_class,
        "phase": phase,
        "volumes": list(volumes or []),
        "critical": critical,
        "priority": priority,
    }
    if scheduled_node is not None:
        pod["scheduled_node"] = scheduled_node
    if node_selector:
        pod["node_selector"] = dict(node_selector)
    if tolerations:
        pod["tolerations"] = list(tolerations)
    return pod


def volume(name, volume_type=None, ref=None, mode=None):
    item = {"name": name}
    if volume_type:
        item["type"] = volume_type
    if ref:
        item["volume_ref"] = ref
    if mode:
        item["volume_mode"] = mode
    return item


def volume_spec(name, volume_type, mode="Filesystem", driver=None):
    item = {"name": name, "type": volume_type, "volume_mode": mode}
    if driver:
        item["driver"] = driver
    return item


def make_event(
    pod=None,
    node=None,
    reason="FailedCreatePodSandBox",
    message="failed to create pod sandbox",
    event_type="Warning",
    timestamp="2026-12-04T10:00:00+08:00",
):
    return {
        "timestamp": timestamp,
        "type": event_type,
        "reason": reason,
        "message": message,
        "pod": pod,
        "node": node,
    }


def scheduling(pod, node, timestamp="2026-12-04T10:00:00+08:00"):
    return {"pod": pod, "node": node, "timestamp": timestamp, "reason": "Scheduled"}


def scenario(
    nodes=None,
    pods=None,
    runtime_classes=None,
    volumes=None,
    scheduling_records=None,
    events=None,
    target="kata-qemu",
    options=None,
):
    data = {
        "target_runtime_class": target,
        "runtime_classes": (
            runtime_classes if runtime_classes is not None else [RUNC_RC, KATA_RC]
        ),
        "nodes": nodes if nodes is not None else [
            kata_node("node-good", labels={"zone": "a"}),
            kata_node("node-good-2", labels={"zone": "b"}),
            runc_node("node-runc", labels={"zone": "c"}),
        ],
        "volumes": volumes or [],
        "pods": pods or [],
        "scheduling": scheduling_records or [],
        "events": events or [],
    }
    if options:
        data["options"] = options
    return data


def validate(data, options=None):
    return validate_scenario(build_scenario(copy.deepcopy(data)), options)


def get_pod(report, key):
    for pod in report.pods:
        if pod.key == key:
            return pod
    raise KeyError("pod not found in report: %s" % key)


def get_node(report, name):
    for node in report.nodes:
        if node.name == name:
            return node
    raise KeyError("node not found in report: %s" % name)


def actions_of_type(report, action_type):
    return [a for a in report.recovery_order if a.action == action_type]


def action_for(report, action_type, target):
    for action in report.recovery_order:
        if action.action == action_type and action.target == target:
            return action
    raise KeyError("action %s/%s not found" % (action_type, target))
