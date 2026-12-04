"""Load migration scenarios from JSON files.

Two layouts are supported:

1. A single scenario JSON containing all six sections
   (``runtime_classes``, ``nodes``, ``pods``, ``volumes``,
   ``scheduling``, ``events``).
2. A directory containing one JSON file per input domain:
   ``runtime_classes.json``, ``nodes.json``, ``pods.json``,
   ``volumes.json``, ``scheduling.json``, ``events.json``.
   Each file may contain either a bare list/object or an object wrapping the
   section under its canonical key.

Only the Python standard library is used. This module never contacts
Kubernetes.
"""

import json
import os
from typing import Any, Dict, Optional

from .models import (
    EventRecord,
    EventSignature,
    MigrationScenario,
    Node,
    PodTemplate,
    RuntimeClassSpec,
    ScenarioError,
    SchedulingRecord,
    ValidationOptions,
    VolumeSpec,
)

SECTION_FILES = {
    "runtime_classes": "runtime_classes.json",
    "nodes": "nodes.json",
    "pods": "pods.json",
    "volumes": "volumes.json",
    "scheduling": "scheduling.json",
    "events": "events.json",
    "event_signatures": "event_signatures.json",
    "options": "options.json",
}


def load_json_text(text: str, source: Optional[str] = None) -> Dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        location = source or "<json>"
        raise ScenarioError(
            "JSON 解析失败 (%s): line %s column %s: %s"
            % (location, exc.lineno, exc.colno, exc.msg)
        )
    if not isinstance(data, dict):
        raise ScenarioError("场景 JSON 顶层必须是对象: %s" % (source or "<json>",))
    return data


def load_scenario_file(path: str) -> MigrationScenario:
    if not os.path.exists(path):
        raise ScenarioError("场景文件不存在: %s" % path)
    with open(path, "r", encoding="utf-8") as handle:
        text = handle.read()
    data = load_json_text(text, source=path)
    return build_scenario(data, source_path=path)


def _section_from_file(path: str, key: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict) and key in data:
        return data[key]
    return data


def load_scenario_from_dir(directory: str) -> MigrationScenario:
    if not os.path.isdir(directory):
        raise ScenarioError("场景目录不存在: %s" % directory)
    merged: Dict[str, Any] = {}
    found_any = False
    for key, filename in SECTION_FILES.items():
        path = os.path.join(directory, filename)
        if os.path.exists(path):
            found_any = True
            merged[key] = _section_from_file(path, key)
    if not found_any:
        raise ScenarioError(
            "目录 %s 中未找到任何受支持的分段 JSON（%s）"
            % (directory, ", ".join(sorted(set(SECTION_FILES.values()))))
        )
    return build_scenario(merged, source_path=directory)


def load_scenario(path: str) -> MigrationScenario:
    """Load a scenario from a JSON file or a directory of section files."""
    if os.path.isdir(path):
        return load_scenario_from_dir(path)
    return load_scenario_file(path)


def _build_options(data: Dict[str, Any]) -> ValidationOptions:
    raw = data.get("options") or {}
    if not isinstance(raw, dict):
        raise ScenarioError("options 必须是对象")
    return ValidationOptions(
        target_runtime_class=raw.get("target_runtime_class"),
        fallback_runtime_class=str(raw.get("fallback_runtime_class", "runc") or "runc"),
        min_fatal_signals=int(raw.get("min_fatal_signals", 1) or 1),
        include_upgrade_projection=bool(
            raw.get("include_upgrade_projection", True)
        ),
    )


def _build_runtime_classes(raw: Any) -> Dict[str, RuntimeClassSpec]:
    specs: Dict[str, RuntimeClassSpec] = {}
    if raw is None:
        return specs
    if isinstance(raw, list):
        entries = raw
    elif isinstance(raw, dict):
        entries = []
        for key, entry in raw.items():
            if isinstance(entry, dict) and not entry.get("name"):
                entry = dict(entry)
                entry["name"] = key
            entries.append(entry)
    else:
        raise ScenarioError("runtime_classes 必须是对象或列表")
    for entry in entries:
        spec = RuntimeClassSpec.from_dict(entry)
        specs[spec.name] = spec
    return specs


def _build_nodes(raw: Any) -> Dict[str, Node]:
    nodes: Dict[str, Node] = {}
    for entry in raw or []:
        node = Node.from_dict(entry)
        nodes[node.name] = node
    return nodes


def _build_volumes(raw: Any) -> Dict[str, VolumeSpec]:
    volumes: Dict[str, VolumeSpec] = {}
    for entry in raw or []:
        volume = VolumeSpec.from_dict(entry)
        volumes[volume.name] = volume
    return volumes


def build_scenario(data: Dict[str, Any], source_path: Optional[str] = None) -> MigrationScenario:
    """Construct a :class:`MigrationScenario` from a plain JSON-compatible dict."""
    if not isinstance(data, dict):
        raise ScenarioError("场景数据必须是 dict")

    options = _build_options(data)
    target = (
        data.get("target_runtime_class")
        or data.get("targetRuntimeClass")
        or options.target_runtime_class
    )
    if not target:
        raise ScenarioError(
            "缺少 target_runtime_class：请指定迁移目标 RuntimeClass 名称"
        )
    target = str(target)

    runtime_classes = _build_runtime_classes(
        data.get("runtime_classes")
        if data.get("runtime_classes") is not None
        else data.get("runtimeClasses")
    )
    if target not in runtime_classes:
        raise ScenarioError(
            "target_runtime_class='%s' 在 runtime_classes 中没有定义" % target
        )

    nodes = _build_nodes(data.get("nodes") or [])
    if not nodes:
        raise ScenarioError("场景至少需要一个 node 条目")

    volumes = _build_volumes(data.get("volumes") or [])
    pods = [PodTemplate.from_dict(item) for item in (data.get("pods") or [])]
    if not pods:
        raise ScenarioError("场景至少需要一个 pod 条目")

    scheduling = [
        SchedulingRecord.from_dict(item)
        for item in (data.get("scheduling") or [])
    ]
    events = [EventRecord.from_dict(item) for item in (data.get("events") or [])]
    signatures = [
        EventSignature.from_dict(item)
        for item in (data.get("event_signatures") or [])
    ]

    return MigrationScenario(
        target_runtime_class=target,
        runtime_classes=runtime_classes,
        nodes=nodes,
        pods=pods,
        volumes=volumes,
        scheduling=scheduling,
        events=events,
        event_signatures=signatures,
        options=options,
        source_path=source_path,
    )


def scenario_to_json_text(scenario: MigrationScenario) -> str:
    """Serialize a loaded scenario back to JSON (mainly for debugging)."""
    import json

    payload = {
        "target_runtime_class": scenario.target_runtime_class,
        "options": {
            "target_runtime_class": scenario.options.target_runtime_class,
            "fallback_runtime_class": scenario.options.fallback_runtime_class,
            "min_fatal_signals": scenario.options.min_fatal_signals,
            "include_upgrade_projection": scenario.options.include_upgrade_projection,
        },
        "runtime_classes": [
            {
                "name": spec.name,
                "handler": spec.handler,
                "runtime_kind": spec.runtime_kind,
                "required_features": spec.required_features,
                "capabilities": spec.capabilities,
                "default_volume_supported": spec.default_volume_supported,
                "fallback_runtime_class": spec.fallback_runtime_class,
            }
            for spec in scenario.runtime_classes.values()
        ],
        "nodes": [
            {
                "name": node.name,
                "features": node.features,
                "handlers": node.handlers,
                "labels": node.labels,
                "taints": [
                    {"key": t.key, "value": t.value, "effect": t.effect}
                    for t in node.taints
                ],
                "unschedulable": node.unschedulable,
                "upgrade_state": node.upgrade_state,
            }
            for node in scenario.nodes.values()
        ],
        "volumes": [
            {
                "name": volume.name,
                "type": volume.volume_type,
                "volume_mode": volume.volume_mode,
                "driver": volume.driver,
            }
            for volume in scenario.volumes.values()
        ],
        "pods": [
            {
                "name": pod.name,
                "namespace": pod.namespace,
                "runtime_class": pod.runtime_class,
                "phase": pod.phase,
                "node_selector": pod.node_selector,
                "tolerations": [
                    {
                        "key": tol.key,
                        "value": tol.value,
                        "effect": tol.effect,
                        "operator": tol.operator,
                    }
                    for tol in pod.tolerations
                ],
                "volumes": [
                    {
                        "name": volume.name,
                        "type": volume.volume_type,
                        "volume_ref": volume.volume_ref,
                        "volume_mode": volume.volume_mode,
                    }
                    for volume in pod.volumes
                ],
                "scheduled_node": pod.scheduled_node,
                "critical": pod.critical,
                "priority": pod.priority,
            }
            for pod in scenario.pods
        ],
        "scheduling": [
            {
                "pod": record.pod,
                "node": record.node,
                "timestamp": record.timestamp,
                "reason": record.reason,
            }
            for record in scenario.scheduling
        ],
        "events": [
            {
                "timestamp": event.timestamp,
                "type": event.event_type,
                "reason": event.reason,
                "message": event.message,
                "pod": event.pod,
                "node": event.node,
                "count": event.count,
            }
            for event in scenario.events
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
