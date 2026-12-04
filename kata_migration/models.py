"""Input domain models for the migration validator.

The validator is offline: every object here is a static snapshot of data
that would normally be collected from a Kubernetes cluster (RuntimeClass
definitions, nodes, pod templates, volumes, scheduling bindings and
events). No Kubernetes client is used anywhere.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class ScenarioError(ValueError):
    """Raised when a scenario snapshot is missing required fields or malformed."""


def _as_str_list(value: Any, field_name: str) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    raise ScenarioError("字段 %s 必须是字符串或字符串列表" % field_name)


def _as_dict(value: Any, field_name: str) -> Dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    raise ScenarioError("字段 %s 必须是 JSON 对象" % field_name)


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "on")
    return bool(value)


@dataclass
class Taint:
    key: str
    value: str = ""
    effect: str = "NoSchedule"

    @classmethod
    def from_dict(cls, data: Any) -> "Taint":
        if isinstance(data, str):
            return cls(key=data)
        if not isinstance(data, dict):
            raise ScenarioError("taint 必须是字符串或对象，实际为 %r" % (data,))
        return cls(
            key=str(data.get("key", "") or ""),
            value=str(data.get("value", "") or ""),
            effect=str(data.get("effect", "NoSchedule") or "NoSchedule"),
        )


@dataclass
class Toleration:
    key: str = ""
    value: str = ""
    effect: str = ""
    operator: str = "Equal"

    @classmethod
    def from_dict(cls, data: Any) -> "Toleration":
        if isinstance(data, str):
            return cls(key=data)
        if not isinstance(data, dict):
            raise ScenarioError("toleration 必须是字符串或对象，实际为 %r" % (data,))
        return cls(
            key=str(data.get("key", "") or ""),
            value=str(data.get("value", "") or ""),
            effect=str(data.get("effect", "") or ""),
            operator=str(data.get("operator", "Equal") or "Equal"),
        )

    def matches(self, taint: Taint) -> bool:
        operator = (self.operator or "Equal").strip()
        if operator == "Exists":
            if self.key and self.key != taint.key:
                return False
            if self.effect and self.effect != taint.effect:
                return False
            return True
        if self.key != taint.key:
            return False
        if self.effect and self.effect != taint.effect:
            return False
        return self.value == taint.value


@dataclass
class VolumeRule:
    """Compatibility policy for one volume type under one RuntimeClass."""

    volume_type: str
    supported: bool = True
    requires_capabilities: List[str] = field(default_factory=list)
    reason: str = ""

    @classmethod
    def from_dict(cls, data: Any, type_name: Optional[str] = None) -> "VolumeRule":
        if isinstance(data, bool):
            return cls(
                volume_type=type_name or "",
                supported=data,
                reason="" if data else "RuntimeClass 策略禁止该卷类型",
            )
        if isinstance(data, str):
            return cls(volume_type=type_name or data, supported=True)
        if not isinstance(data, dict):
            raise ScenarioError("volume_rule 必须是布尔值或对象，实际为 %r" % (data,))
        volume_type = str(
            data.get("type") or data.get("volume_type") or type_name or ""
        )
        requires = data.get("requires_capabilities")
        if requires is None:
            requires = data.get("requires", [])
        return cls(
            volume_type=volume_type,
            supported=_as_bool(data.get("supported"), True),
            requires_capabilities=_as_str_list(requires, "requires_capabilities"),
            reason=str(data.get("reason", "") or ""),
        )


@dataclass
class RuntimeClassSpec:
    """A RuntimeClass handler and the node/volume capabilities it needs."""

    name: str
    handler: str
    runtime_kind: str = "kata"
    required_features: List[str] = field(default_factory=list)
    capabilities: List[str] = field(default_factory=list)
    volume_rules: Dict[str, VolumeRule] = field(default_factory=dict)
    default_volume_supported: bool = True
    fallback_runtime_class: Optional[str] = "runc"
    description: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RuntimeClassSpec":
        if not isinstance(data, dict):
            raise ScenarioError("runtime_classes 条目必须是对象")
        name = str(data.get("name") or data.get("runtime_class") or "")
        if not name:
            raise ScenarioError("RuntimeClass 缺少 name 字段: %r" % (data,))
        handler = str(data.get("handler") or name)

        capabilities = data.get("capabilities")
        if capabilities is None:
            capability_map = _as_dict(
                data.get("capability_requirements"), "capability_requirements"
            )
            capabilities = [key for key, enabled in capability_map.items() if enabled]

        volume_rules: Dict[str, VolumeRule] = {}
        raw_rules = data.get("volume_rules")
        if raw_rules is None:
            raw_rules = data.get("volume_constraints")
        raw_rules = _as_dict(raw_rules, "volume_rules")
        for volume_type, rule_data in raw_rules.items():
            rule = VolumeRule.from_dict(rule_data, type_name=str(volume_type))
            if not rule.volume_type:
                rule.volume_type = str(volume_type)
            volume_rules[rule.volume_type] = rule

        return cls(
            name=name,
            handler=handler,
            runtime_kind=str(data.get("runtime_kind", "kata") or "kata"),
            required_features=_as_str_list(
                data.get("required_features"), "required_features"
            ),
            capabilities=_as_str_list(capabilities, "capabilities"),
            volume_rules=volume_rules,
            default_volume_supported=_as_bool(
                data.get("default_volume_supported"), True
            ),
            fallback_runtime_class=(
                str(data["fallback_runtime_class"])
                if data.get("fallback_runtime_class")
                else "runc"
            ),
            description=str(data.get("description", "") or ""),
        )

    def has_capability(self, capability: str) -> bool:
        return capability in self.capabilities


@dataclass
class Node:
    name: str
    features: List[str] = field(default_factory=list)
    handlers: List[str] = field(default_factory=lambda: ["runc"])
    labels: Dict[str, str] = field(default_factory=dict)
    taints: List[Taint] = field(default_factory=list)
    unschedulable: bool = False
    upgrade_state: str = "ready"

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Node":
        if not isinstance(data, dict):
            raise ScenarioError("nodes 条目必须是对象")
        name = str(data.get("name") or data.get("node") or "")
        if not name:
            raise ScenarioError("Node 缺少 name 字段: %r" % (data,))
        labels = {str(k): str(v) for k, v in _as_dict(data.get("labels"), "labels").items()}
        taints = [Taint.from_dict(item) for item in data.get("taints", []) or []]
        handlers = _as_str_list(data.get("handlers"), "handlers")
        if not handlers:
            handlers = ["runc"]
        return cls(
            name=name,
            features=_as_str_list(data.get("features"), "features"),
            handlers=handlers,
            labels=labels,
            taints=taints,
            unschedulable=_as_bool(
                data.get("unschedulable", data.get("cordoned")), False
            ),
            upgrade_state=str(data.get("upgrade_state", "ready") or "ready"),
        )


@dataclass
class VolumeSpec:
    """Catalog entry describing the resolved backend of a volume."""

    name: str
    volume_type: str
    volume_mode: str = "Filesystem"
    driver: Optional[str] = None

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "VolumeSpec":
        if not isinstance(data, dict):
            raise ScenarioError("volumes 条目必须是对象")
        name = str(data.get("name") or "")
        volume_type = str(
            data.get("type") or data.get("volume_type") or ""
        )
        if not name or not volume_type:
            raise ScenarioError(
                "Volume 必须包含 name 和 type: %r" % (data,)
            )
        return cls(
            name=name,
            volume_type=volume_type,
            volume_mode=str(data.get("volume_mode", "Filesystem") or "Filesystem"),
            driver=(str(data["driver"]) if data.get("driver") else None),
        )


@dataclass
class PodVolume:
    """A volume referenced by a pod template."""

    name: str
    volume_type: str = ""
    volume_ref: Optional[str] = None
    volume_mode: Optional[str] = None

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PodVolume":
        if isinstance(data, str):
            return cls(name=data)
        if not isinstance(data, dict):
            raise ScenarioError("pod volumes 条目必须是对象或字符串")
        name = str(data.get("name") or "")
        if not name:
            raise ScenarioError("Pod volume 缺少 name: %r" % (data,))
        volume_ref = data.get("volume_ref") or data.get("volume") or data.get("ref")
        volume_mode = data.get("volume_mode")
        return cls(
            name=name,
            volume_type=str(
                data.get("type") or data.get("volume_type") or ""
            ),
            volume_ref=(str(volume_ref) if volume_ref else None),
            volume_mode=(str(volume_mode) if volume_mode else None),
        )


@dataclass
class PodTemplate:
    """A pod template (or observed pod) participating in the migration."""

    name: str
    namespace: str = "default"
    runtime_class: str = "runc"
    target_runtime_class: Optional[str] = None
    phase: str = "Pending"
    node_selector: Dict[str, str] = field(default_factory=dict)
    tolerations: List[Toleration] = field(default_factory=list)
    volumes: List[PodVolume] = field(default_factory=list)
    scheduled_node: Optional[str] = None
    critical: bool = False
    priority: int = 0

    @property
    def key(self) -> str:
        return "%s/%s" % (self.namespace or "default", self.name)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PodTemplate":
        if not isinstance(data, dict):
            raise ScenarioError("pods 条目必须是对象")
        name = str(data.get("name") or "")
        if not name:
            raise ScenarioError("Pod 缺少 name 字段: %r" % (data,))
        node_selector = {
            str(k): str(v)
            for k, v in _as_dict(data.get("node_selector"), "node_selector").items()
        }
        tolerations = [
            Toleration.from_dict(item)
            for item in data.get("tolerations", []) or []
        ]
        volumes = [
            PodVolume.from_dict(item) for item in data.get("volumes", []) or []
        ]
        scheduled_node = data.get("scheduled_node") or data.get("node")
        return cls(
            name=name,
            namespace=str(data.get("namespace", "default") or "default"),
            runtime_class=str(
                data.get("runtime_class")
                or data.get("runtimeClassName")
                or "runc"
            ),
            target_runtime_class=(
                str(data["target_runtime_class"])
                if data.get("target_runtime_class")
                else None
            ),
            phase=str(data.get("phase", "Pending") or "Pending"),
            node_selector=node_selector,
            tolerations=tolerations,
            volumes=volumes,
            scheduled_node=(str(scheduled_node) if scheduled_node else None),
            critical=_as_bool(data.get("critical"), False),
            priority=int(data.get("priority", 0) or 0),
        )


@dataclass
class SchedulingRecord:
    """A scheduling/binding observation: pod was placed on a node."""

    pod: str
    node: str
    timestamp: Optional[str] = None
    reason: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SchedulingRecord":
        if not isinstance(data, dict):
            raise ScenarioError("scheduling 条目必须是对象")
        pod = str(data.get("pod") or data.get("pod_ref") or "")
        node = str(data.get("node") or data.get("node_name") or "")
        if not pod or not node:
            raise ScenarioError("scheduling 记录必须包含 pod 和 node: %r" % (data,))
        return cls(
            pod=pod,
            node=node,
            timestamp=(str(data["timestamp"]) if data.get("timestamp") else None),
            reason=str(data.get("reason", "") or ""),
        )


@dataclass
class EventRecord:
    """A Kubernetes event snapshot used to detect Kata startup failures."""

    timestamp: Optional[str] = None
    event_type: str = "Normal"
    reason: str = ""
    message: str = ""
    pod: Optional[str] = None
    node: Optional[str] = None
    count: int = 1

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EventRecord":
        if not isinstance(data, dict):
            raise ScenarioError("events 条目必须是对象")
        pod = data.get("pod") or data.get("involved_object")
        if isinstance(pod, dict):
            pod = pod.get("name")
        return cls(
            timestamp=(str(data["timestamp"]) if data.get("timestamp") else None),
            event_type=str(data.get("type") or data.get("event_type") or "Normal"),
            reason=str(data.get("reason", "") or ""),
            message=str(data.get("message", "") or ""),
            pod=(str(pod) if pod else None),
            node=(str(data["node"]) if data.get("node") else None),
            count=int(data.get("count", 1) or 1),
        )


@dataclass
class EventSignature:
    """Pattern set classifying an event as a migration-blocking failure."""

    signature_id: str
    category: str
    severity: str = "fatal"
    reasons: List[str] = field(default_factory=list)
    patterns: List[str] = field(default_factory=list)
    description: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EventSignature":
        return cls(
            signature_id=str(data.get("id") or data.get("signature_id") or ""),
            category=str(data.get("category", "sandbox") or "sandbox"),
            severity=str(data.get("severity", "fatal") or "fatal"),
            reasons=_as_str_list(data.get("reasons"), "reasons"),
            patterns=_as_str_list(data.get("patterns"), "patterns"),
            description=str(data.get("description", "") or ""),
        )


@dataclass
class ValidationOptions:
    target_runtime_class: Optional[str] = None
    fallback_runtime_class: str = "runc"
    min_fatal_signals: int = 1
    include_upgrade_projection: bool = True


@dataclass
class MigrationScenario:
    target_runtime_class: str
    runtime_classes: Dict[str, RuntimeClassSpec]
    nodes: Dict[str, Node]
    pods: List[PodTemplate]
    volumes: Dict[str, VolumeSpec]
    scheduling: List[SchedulingRecord]
    events: List[EventRecord]
    event_signatures: List[EventSignature] = field(default_factory=list)
    options: ValidationOptions = field(default_factory=ValidationOptions)
    source_path: Optional[str] = None

    def runtime_class(self, name: str) -> RuntimeClassSpec:
        if name not in self.runtime_classes:
            raise ScenarioError("场景中未定义 RuntimeClass: %s" % name)
        return self.runtime_classes[name]
