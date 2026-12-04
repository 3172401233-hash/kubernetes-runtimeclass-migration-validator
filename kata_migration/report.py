"""Report structures and human-readable rendering for the validator."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .constants import STAGE_NAMES


@dataclass
class Check:
    code: str
    category: str
    severity: str
    message: str
    expected: Optional[str] = None
    actual: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "category": self.category,
            "severity": self.severity,
            "message": self.message,
            "expected": self.expected,
            "actual": self.actual,
        }


@dataclass
class NodeReport:
    name: str
    upgrade_state: str
    unschedulable: bool
    target_runtime_class: str
    target_compatible: bool
    fallback_compatible: bool
    upgradeable: bool
    projected_compatible: bool
    hardware_blockers: List[str] = field(default_factory=list)
    software_gaps: List[str] = field(default_factory=list)
    checks: List[Check] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "upgrade_state": self.upgrade_state,
            "unschedulable": self.unschedulable,
            "target_runtime_class": self.target_runtime_class,
            "target_compatible": self.target_compatible,
            "fallback_compatible": self.fallback_compatible,
            "upgradeable": self.upgradeable,
            "projected_compatible_after_upgrade": self.projected_compatible,
            "hardware_blockers": self.hardware_blockers,
            "software_gaps": self.software_gaps,
            "checks": [check.to_dict() for check in self.checks],
        }


@dataclass
class VolumeFinding:
    pod_volume: str
    volume_type: str
    resolved_volume: str
    blocking: bool
    checks: List[Check] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pod_volume": self.pod_volume,
            "volume_type": self.volume_type,
            "resolved_volume": self.resolved_volume,
            "blocking": self.blocking,
            "checks": [check.to_dict() for check in self.checks],
        }


@dataclass
class FailureSignal:
    signature_id: str
    category: str
    severity: str
    reason: str
    message: str
    timestamp: Optional[str]
    event_index: int
    matched: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "signature_id": self.signature_id,
            "category": self.category,
            "severity": self.severity,
            "reason": self.reason,
            "message": self.message,
            "timestamp": self.timestamp,
            "event_index": self.event_index,
            "matched": self.matched,
        }


@dataclass
class PodReport:
    key: str
    namespace: str
    name: str
    input_phase: str
    spec_runtime_class: str
    target_runtime_class: str
    migration_phase: str
    current_node: Optional[str]
    current_node_compatible: Optional[bool]
    available_nodes: List[str] = field(default_factory=list)
    future_available_nodes: List[str] = field(default_factory=list)
    volume_blocked: bool = False
    volume_findings: List[VolumeFinding] = field(default_factory=list)
    failure_signals: List[FailureSignal] = field(default_factory=list)
    current_node_checks: List[Check] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    critical: bool = False
    priority: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pod": self.key,
            "namespace": self.namespace,
            "name": self.name,
            "input_phase": self.input_phase,
            "spec_runtime_class": self.spec_runtime_class,
            "target_runtime_class": self.target_runtime_class,
            "migration_phase": self.migration_phase,
            "current_node": self.current_node,
            "current_node_compatible": self.current_node_compatible,
            "available_nodes": self.available_nodes,
            "future_available_nodes": self.future_available_nodes,
            "volume_blocked": self.volume_blocked,
            "volume_findings": [item.to_dict() for item in self.volume_findings],
            "failure_signals": [item.to_dict() for item in self.failure_signals],
            "current_node_checks": [check.to_dict() for check in self.current_node_checks],
            "reasons": list(self.reasons),
            "critical": self.critical,
            "priority": self.priority,
        }


@dataclass
class ErroneousSchedule:
    pod: str
    namespace: str
    name: str
    node: str
    spec_runtime_class: str
    target_runtime_class: str
    migration_phase: str
    volume_blocked: bool
    alternative_nodes: List[str]
    check_codes: List[str]
    reasons: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pod": self.pod,
            "namespace": self.namespace,
            "name": self.name,
            "node": self.node,
            "spec_runtime_class": self.spec_runtime_class,
            "target_runtime_class": self.target_runtime_class,
            "migration_phase": self.migration_phase,
            "volume_blocked": self.volume_blocked,
            "alternative_nodes": self.alternative_nodes,
            "check_codes": self.check_codes,
            "reasons": list(self.reasons),
        }


@dataclass
class BlockedPod:
    pod: str
    migration_phase: str
    blockers: List[str]
    recommended_action: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pod": self.pod,
            "migration_phase": self.migration_phase,
            "blockers": list(self.blockers),
            "recommended_action": self.recommended_action,
        }


@dataclass
class RecoveryAction:
    id: str
    stage: int
    stage_name: str
    sequence: int
    action: str
    target: str
    reason: str
    details: Dict[str, Any] = field(default_factory=dict)
    suggested_command: Optional[str] = None
    steps: List[str] = field(default_factory=list)
    depends_on: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "stage": self.stage,
            "stage_name": self.stage_name,
            "sequence": self.sequence,
            "action": self.action,
            "target": self.target,
            "reason": self.reason,
            "details": self.details,
            "suggested_command": self.suggested_command,
            "steps": list(self.steps),
            "depends_on": list(self.depends_on),
        }


@dataclass
class MigrationReport:
    target_runtime_class: str
    fallback_runtime_class: str
    summary: Dict[str, Any]
    nodes: List[NodeReport]
    pods: List[PodReport]
    erroneous_schedules: List[ErroneousSchedule]
    blocked_pods: List[BlockedPod]
    rollback_candidates: List[str]
    recovery_order: List[RecoveryAction]
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tool": "kata-runtimeclass-migration-validator",
            "mode": "offline-static-analysis",
            "connects_to_kubernetes": False,
            "target_runtime_class": self.target_runtime_class,
            "fallback_runtime_class": self.fallback_runtime_class,
            "summary": self.summary,
            "nodes": [node.to_dict() for node in self.nodes],
            "pods": [pod.to_dict() for pod in self.pods],
            "erroneous_schedules": [item.to_dict() for item in self.erroneous_schedules],
            "blocked_pods": [item.to_dict() for item in self.blocked_pods],
            "rollback_candidates": list(self.rollback_candidates),
            "recovery_order": [action.to_dict() for action in self.recovery_order],
            "warnings": list(self.warnings),
        }

    def to_json(self, indent: int = 2) -> str:
        import json

        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, sort_keys=False)


PHASE_LABELS = {
    "healthy_kata": "已在 Kata 且健康",
    "erroneous_schedule": "错误调度到不支持节点",
    "rollback_required": "Kata 失败，需要回滚 runc",
    "blocked_volume": "卷类型/模式不兼容",
    "blocked_no_node": "全集群无可用 Kata 节点",
    "waiting_node_upgrade": "等待部分节点升级",
    "ready_to_migrate": "旧 runc Pod，可迁移",
    "awaiting_scheduling": "目标 RC 但尚未绑定节点",
    "completed": "已完成（终态）",
}


def render_text(report: MigrationReport) -> str:
    """Render a compact Chinese text report suitable for CLI output."""
    lines: List[str] = []
    lines.append("=" * 72)
    lines.append("Runc -> Kata RuntimeClass 迁移校验报告（离线静态分析，不连接 Kubernetes）")
    lines.append("目标 RuntimeClass: %s    回滚 RuntimeClass: %s"
                 % (report.target_runtime_class, report.fallback_runtime_class))
    lines.append("=" * 72)

    summary = report.summary
    lines.append("")
    lines.append("【总览】")
    lines.append("  节点总数 %d（Kata 就绪 %d，可升级 %d，硬件不兼容 %d）"
                 % (summary["nodes_total"], summary["nodes_kata_ready"],
                    summary["nodes_upgradeable"], summary["nodes_hardware_incompatible"]))
    lines.append("  Pod 总数 %d；错误调度 %d；阻塞 Pod %d；回滚候选 %d；恢复动作 %d"
                 % (summary["pods_total"], len(report.erroneous_schedules),
                    len(report.blocked_pods), len(report.rollback_candidates),
                    len(report.recovery_order)))
    phase_counts = summary.get("phases", {})
    if phase_counts:
        phase_text = "；".join(
            "%s=%d" % (PHASE_LABELS.get(phase, phase), count)
            for phase, count in sorted(phase_counts.items())
        )
        lines.append("  阶段分布: %s" % phase_text)

    lines.append("")
    lines.append("【节点能力】")
    for node in report.nodes:
        flag = "OK " if node.target_compatible else "BAD"
        state = node.upgrade_state
        lines.append("  [%s] %-18s state=%-12s target=%s fallback=%s"
                     % (flag, node.name, state,
                        "compatible" if node.target_compatible else "INCOMPATIBLE",
                        "ok" if node.fallback_compatible else "missing"))
        for check in node.checks:
            if check.severity == "blocking":
                lines.append("        - [%s] %s" % (check.code, check.message))
        if node.hardware_blockers:
            lines.append("        硬件阻断(不可软件升级): %s"
                         % ", ".join(node.hardware_blockers))
        if node.software_gaps:
            lines.append("        软件缺口(可升级修复): %s"
                         % ", ".join(node.software_gaps))

    lines.append("")
    lines.append("【Pod 迁移阶段与可用节点】")
    for pod in report.pods:
        lines.append("  * %-32s %-22s spec_rc=%s"
                     % (pod.key, PHASE_LABELS.get(pod.migration_phase, pod.migration_phase),
                        pod.spec_runtime_class))
        lines.append("      当前节点: %s (target 兼容: %s)"
                     % (pod.current_node or "<未绑定>",
                        pod.current_node_compatible))
        lines.append("      可用 Kata 节点: %s"
                     % (", ".join(pod.available_nodes) if pod.available_nodes else "<无>"))
        if pod.future_available_nodes:
            lines.append("      升级后可用节点: %s" % ", ".join(pod.future_available_nodes))
        for reason in pod.reasons:
            lines.append("      原因: %s" % reason)
        for finding in pod.volume_findings:
            for check in finding.checks:
                marker = "阻断" if check.severity == "blocking" else check.severity
                lines.append("      卷[%s/%s] %s: [%s] %s"
                             % (finding.pod_volume, finding.volume_type, marker,
                                check.code, check.message))
        for signal in pod.failure_signals:
            lines.append("      事件信号: [%s/%s] %s"
                         % (signal.signature_id, signal.category, signal.matched))

    lines.append("")
    lines.append("【错误调度】")
    if not report.erroneous_schedules:
        lines.append("  （无）")
    for item in report.erroneous_schedules:
        lines.append("  ! %s -> 节点 %s (spec RC=%s) 阶段=%s"
                     % (item.pod, item.node, item.spec_runtime_class,
                        item.migration_phase))
        for reason in item.reasons:
            lines.append("      - %s" % reason)
        if item.alternative_nodes:
            lines.append("      可选替代节点: %s" % ", ".join(item.alternative_nodes))

    lines.append("")
    lines.append("【阻塞 Pod】")
    if not report.blocked_pods:
        lines.append("  （无）")
    for item in report.blocked_pods:
        lines.append("  # %s [%s] 建议: %s"
                     % (item.pod, item.migration_phase, item.recommended_action))
        for blocker in item.blockers:
            lines.append("      - %s" % blocker)

    lines.append("")
    lines.append("【恢复顺序】")
    if not report.recovery_order:
        lines.append("  （无需恢复动作）")
    for action in report.recovery_order:
        lines.append("  %02d. [stage%d %s] %s -> %s"
                     % (action.sequence, action.stage,
                        STAGE_NAMES.get(action.stage, ""), action.action, action.target))
        lines.append("      理由: %s" % action.reason)
        if action.depends_on:
            lines.append("      依赖: %s" % ", ".join(action.depends_on))
        if action.suggested_command:
            lines.append("      建议命令(需人工执行, 工具不连接集群): %s"
                         % action.suggested_command)
        for step in action.steps:
            lines.append("      步骤: %s" % step)

    if report.warnings:
        lines.append("")
        lines.append("【输入告警】")
        for warning in report.warnings:
            lines.append("  - %s" % warning)

    lines.append("")
    lines.append("提示: 本报告基于输入快照离线计算，不会调用 Kubernetes API；"
                 "所有命令均为建议，需由运维在集群中执行。")
    return "\n".join(lines)
