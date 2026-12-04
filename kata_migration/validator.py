"""Migration validation engine.

The engine consumes a :class:`~kata_migration.models.MigrationScenario`
static snapshot and produces a :class:`~kata_migration.report.MigrationReport`
with per-pod available nodes, migration phases, erroneous schedules,
blocked pods and an ordered recovery plan.

It deliberately performs no I/O against Kubernetes: all facts come from
the loaded scenario object.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import constants as C
from .catalog import (
    DEFAULT_EVENT_SIGNATURES,
    is_hardware_feature,
    match_event,
    resolve_volume_rule,
)
from .models import (
    EventRecord,
    MigrationScenario,
    Node,
    PodTemplate,
    RuntimeClassSpec,
    ScenarioError,
    ValidationOptions,
)
from .report import (
    BlockedPod,
    Check,
    ErroneousSchedule,
    FailureSignal,
    MigrationReport,
    NodeReport,
    PodReport,
    RecoveryAction,
    VolumeFinding,
)


@dataclass
class _ActionSpec:
    stage: int
    action: str
    target: str
    reason: str
    sort_key: Tuple[Any, ...]
    ref: str
    details: Dict[str, Any] = field(default_factory=dict)
    suggested_command: Optional[str] = None
    steps: List[str] = field(default_factory=list)
    deps_refs: List[str] = field(default_factory=list)


class MigrationValidator:
    """Validate one migration scenario and build the recovery plan."""

    def __init__(
        self,
        scenario: MigrationScenario,
        options: Optional[ValidationOptions] = None,
    ) -> None:
        self.scenario = scenario
        self.options = options or scenario.options or ValidationOptions()
        self.target_name = (
            self.options.target_runtime_class or scenario.target_runtime_class
        )
        if self.target_name not in scenario.runtime_classes:
            raise ScenarioError(
                "目标 RuntimeClass '%s' 未在 runtime_classes 中定义"
                % self.target_name
            )
        self.target_rc: RuntimeClassSpec = scenario.runtime_classes[self.target_name]
        self.fallback_name = (
            self.options.fallback_runtime_class
            or self.target_rc.fallback_runtime_class
            or "runc"
        )
        if self.fallback_name in scenario.runtime_classes:
            self.fallback_rc = scenario.runtime_classes[self.fallback_name]
        else:
            self.fallback_rc = RuntimeClassSpec(
                name=self.fallback_name,
                handler=self.fallback_name,
                runtime_kind="runc",
            )
        self.signatures = (
            list(scenario.event_signatures)
            if scenario.event_signatures
            else list(DEFAULT_EVENT_SIGNATURES)
        )
        self.warnings: List[str] = []
        self._node_reports: Dict[str, NodeReport] = {}

    # -- node evaluation ----------------------------------------------------

    def evaluate_node(self, node: Node) -> NodeReport:
        checks: List[Check] = []

        handler_ok = self.target_rc.handler in node.handlers
        if not handler_ok:
            checks.append(
                Check(
                    code=C.CODE_RUNTIME_HANDLER_UNSUPPORTED,
                    category=C.CATEGORY_RUNTIME,
                    severity=C.SEVERITY_BLOCKING,
                    message=(
                        "节点 %s 未注册 RuntimeClass handler '%s'；已注册: %s。"
                        "常见于部分节点升级尚未安装/配置 Kata 运行时。"
                        % (
                            node.name,
                            self.target_rc.handler,
                            ", ".join(node.handlers) or "<none>",
                        )
                    ),
                    expected=self.target_rc.handler,
                    actual=", ".join(node.handlers),
                )
            )

        missing_features = [
            feature
            for feature in self.target_rc.required_features
            if feature not in node.features
        ]
        for feature in missing_features:
            checks.append(
                Check(
                    code=C.CODE_NODE_FEATURE_MISSING,
                    category=C.CATEGORY_FEATURE,
                    severity=C.SEVERITY_BLOCKING,
                    message=(
                        "节点 %s 缺少目标 RuntimeClass 必需特性 '%s'；"
                        "当前特性: %s"
                        % (
                            node.name,
                            feature,
                            ", ".join(node.features) or "<none>",
                        )
                    ),
                    expected=feature,
                    actual=", ".join(node.features),
                )
            )

        if node.unschedulable:
            checks.append(
                Check(
                    code=C.CODE_NODE_CORDONED,
                    category=C.CATEGORY_SCHEDULE,
                    severity=C.SEVERITY_INFO,
                    message=(
                        "节点 %s 已 cordon（unschedulable），不会接收新调度；"
                        "已绑定的 Pod 仍可运行。" % node.name
                    ),
                )
            )

        target_compatible = handler_ok and not missing_features
        hardware_blockers = [
            feature for feature in missing_features if is_hardware_feature(feature)
        ]
        software_gaps = [
            feature
            for feature in missing_features
            if not is_hardware_feature(feature)
        ]
        if not handler_ok:
            software_gaps.append("handler:%s" % self.target_rc.handler)

        upgradeable = (
            not hardware_blockers and bool(software_gaps)
        )
        projected_compatible = not hardware_blockers
        fallback_compatible = self.fallback_rc.handler in node.handlers

        return NodeReport(
            name=node.name,
            upgrade_state=node.upgrade_state,
            unschedulable=node.unschedulable,
            target_runtime_class=self.target_name,
            target_compatible=target_compatible,
            fallback_compatible=fallback_compatible,
            upgradeable=upgradeable,
            projected_compatible=projected_compatible,
            hardware_blockers=hardware_blockers,
            software_gaps=software_gaps,
            checks=checks,
        )

    def schedule_checks(self, pod: PodTemplate, node: Node) -> List[Check]:
        checks: List[Check] = []
        for key, expected in pod.node_selector.items():
            actual = node.labels.get(key)
            if actual != expected:
                checks.append(
                    Check(
                        code=C.CODE_NODE_SELECTOR_MISMATCH,
                        category=C.CATEGORY_SCHEDULE,
                        severity=C.SEVERITY_BLOCKING,
                        message=(
                            "Pod %s 的 nodeSelector %s=%s 与节点 %s 标签 "
                            "%s=%r 不匹配"
                            % (pod.key, key, expected, node.name, key, actual)
                        ),
                        expected="%s=%s" % (key, expected),
                        actual="%s=%r" % (key, actual),
                    )
                )
        for taint in node.taints:
            if taint.effect not in ("NoSchedule", "NoExecute"):
                continue
            if not any(toleration.matches(taint) for toleration in pod.tolerations):
                checks.append(
                    Check(
                        code=C.CODE_NODE_TAINT_UNTOLERATED,
                        category=C.CATEGORY_SCHEDULE,
                        severity=C.SEVERITY_BLOCKING,
                        message=(
                            "节点 %s 污点 %s=%s:%s 未被 Pod %s 的 tolerations 容忍"
                            % (
                                node.name,
                                taint.key,
                                taint.value,
                                taint.effect,
                                pod.key,
                            )
                        ),
                        expected="toleration for %s:%s" % (taint.key, taint.effect),
                        actual="no matching toleration",
                    )
                )
        return checks

    def constraints_match(self, pod: PodTemplate, node: Node) -> bool:
        return not self.schedule_checks(pod, node)

    # -- volume evaluation --------------------------------------------------

    def resolve_effective_volume(
        self, pod_volume: Any
    ) -> Tuple[str, str, Optional[Any], List[Check]]:
        checks: List[Check] = []
        spec = None
        if pod_volume.volume_ref:
            spec = self.scenario.volumes.get(pod_volume.volume_ref)
            if spec is None:
                checks.append(
                    Check(
                        code=C.CODE_VOLUME_REFERENCE_MISSING,
                        category=C.CATEGORY_VOLUME,
                        severity=C.SEVERITY_BLOCKING,
                        message=(
                            "卷 %s 引用的卷定义 '%s' 不存在于 volumes 输入中"
                            % (pod_volume.name, pod_volume.volume_ref)
                        ),
                        expected="volume catalog entry %s" % pod_volume.volume_ref,
                        actual="missing",
                    )
                )

        if pod_volume.volume_type and pod_volume.volume_type != "persistentVolumeClaim":
            effective_type = pod_volume.volume_type
        elif spec is not None:
            effective_type = spec.volume_type
        else:
            effective_type = pod_volume.volume_type or "persistentVolumeClaim"

        mode = (
            pod_volume.volume_mode
            or (spec.volume_mode if spec is not None else None)
            or "Filesystem"
        )
        return effective_type, mode, spec, checks

    def evaluate_volumes(
        self, pod: PodTemplate, rc: RuntimeClassSpec
    ) -> Tuple[List[VolumeFinding], bool]:
        findings: List[VolumeFinding] = []
        blocked = False

        for pod_volume in pod.volumes:
            checks: List[Check] = []
            effective_type, mode, _spec, ref_checks = self.resolve_effective_volume(
                pod_volume
            )
            checks.extend(ref_checks)
            resolved_name = pod_volume.volume_ref or pod_volume.name

            if not effective_type:
                checks.append(
                    Check(
                        code=C.CODE_VOLUME_SPEC_INVALID,
                        category=C.CATEGORY_VOLUME,
                        severity=C.SEVERITY_BLOCKING,
                        message=(
                            "Pod %s 卷 %s 既没有 type 也没有可解析的 volume_ref"
                            % (pod.key, pod_volume.name)
                        ),
                    )
                )
            elif rc.runtime_kind != "runc":
                rule, source = resolve_volume_rule(
                    effective_type,
                    rc.volume_rules,
                    rc.default_volume_supported,
                )
                if rule is None:
                    checks.append(
                        Check(
                            code=C.CODE_VOLUME_TYPE_UNKNOWN,
                            category=C.CATEGORY_VOLUME,
                            severity=C.SEVERITY_WARNING,
                            message=(
                                "卷类型 '%s' 没有显式兼容规则，按 RuntimeClass %s "
                                "的默认策略允许（建议在输入中补充 volume_rules）"
                                % (effective_type, rc.name)
                            ),
                        )
                    )
                else:
                    if not rule.supported:
                        checks.append(
                            Check(
                                code=C.CODE_VOLUME_TYPE_UNSUPPORTED,
                                category=C.CATEGORY_VOLUME,
                                severity=C.SEVERITY_BLOCKING,
                                message=(
                                    "Pod %s 卷 %s 类型 '%s' 不被 RuntimeClass %s "
                                    "(handler=%s, 规则来源=%s) 支持：%s"
                                    % (
                                        pod.key,
                                        pod_volume.name,
                                        effective_type,
                                        rc.name,
                                        rc.handler,
                                        source,
                                        rule.reason or "策略拒绝",
                                    )
                                ),
                                expected="supported volume type",
                                actual=effective_type,
                            )
                        )
                    for capability in rule.requires_capabilities:
                        if not rc.has_capability(capability):
                            checks.append(
                                Check(
                                    code=C.CODE_VOLUME_CAPABILITY_MISSING,
                                    category=C.CATEGORY_VOLUME,
                                    severity=C.SEVERITY_BLOCKING,
                                    message=(
                                        "卷类型 '%s' 需要运行时能力 '%s'，但 handler "
                                        "%s 仅声明能力: %s"
                                        % (
                                            effective_type,
                                            capability,
                                            rc.handler,
                                            ", ".join(rc.capabilities) or "<none>",
                                        )
                                    ),
                                    expected=capability,
                                    actual=", ".join(rc.capabilities),
                                )
                            )

                if mode == "Block" and not rc.has_capability("block_volume"):
                    checks.append(
                        Check(
                            code=C.CODE_VOLUME_BLOCK_MODE_UNSUPPORTED,
                            category=C.CATEGORY_VOLUME,
                            severity=C.SEVERITY_BLOCKING,
                            message=(
                                "Pod %s 卷 %s 为 volumeMode=Block，但 handler %s "
                                "未声明 block_volume 能力"
                                % (pod.key, pod_volume.name, rc.handler)
                            ),
                            expected="block_volume",
                            actual=", ".join(rc.capabilities),
                        )
                    )
            # runc (runtime_kind == "runc") has no VM boundary: kubelet/CSI
            # mounts are delivered into the container, so volume type policy
            # is not a runtime sandbox blocker.

            finding_blocking = any(
                check.severity == C.SEVERITY_BLOCKING for check in checks
            )
            blocked = blocked or finding_blocking
            findings.append(
                VolumeFinding(
                    pod_volume=pod_volume.name,
                    volume_type=effective_type,
                    resolved_volume=resolved_name,
                    blocking=finding_blocking,
                    checks=checks,
                )
            )
        return findings, blocked

    # -- events -------------------------------------------------------------

    def event_belongs_to_pod(self, event: EventRecord, pod: PodTemplate) -> bool:
        ref = event.pod
        if not ref:
            return False
        if ref == pod.key or ref == pod.name:
            return True
        if "/" in ref:
            namespace, name = ref.split("/", 1)
            if namespace == pod.namespace and name == pod.name:
                return True
        return False

    def evaluate_events(self, pod: PodTemplate) -> List[FailureSignal]:
        signals: List[FailureSignal] = []
        for index, event in enumerate(self.scenario.events):
            if not self.event_belongs_to_pod(event, pod):
                continue
            if (event.event_type or "Normal").strip().lower() != "warning":
                continue
            matched = match_event(event, self.signatures)
            if matched is None:
                continue
            signature, matched_text = matched
            signals.append(
                FailureSignal(
                    signature_id=signature.signature_id,
                    category=signature.category,
                    severity=signature.severity,
                    reason=event.reason,
                    message=event.message,
                    timestamp=event.timestamp,
                    event_index=index,
                    matched=matched_text,
                )
            )
        return signals

    # -- binding helpers ----------------------------------------------------

    def build_bindings(self) -> Dict[str, str]:
        bindings: Dict[str, str] = {}
        for record in self.scenario.scheduling:
            bindings[record.pod] = record.node
            if "/" in record.pod:
                _namespace, name = record.pod.split("/", 1)
                bindings.setdefault(name, record.node)
        return bindings

    def resolve_binding(self, pod: PodTemplate, bindings: Dict[str, str]) -> Optional[str]:
        if pod.scheduled_node:
            return pod.scheduled_node
        return bindings.get(pod.key) or bindings.get(pod.name)

    def fallback_candidates(self, pod: PodTemplate) -> Tuple[List[str], bool]:
        nodes: List[str] = []
        for node in sorted(self.scenario.nodes.values(), key=lambda item: item.name):
            report = self._node_reports.get(node.name)
            if report is None:
                report = self.evaluate_node(node)
            if (
                report.fallback_compatible
                and not node.unschedulable
                and self.constraints_match(pod, node)
            ):
                nodes.append(node.name)
        _findings, volume_blocked = self.evaluate_volumes(pod, self.fallback_rc)
        return nodes, volume_blocked

    # -- per-pod analysis ----------------------------------------------------

    def analyze_pod(
        self,
        pod: PodTemplate,
        node_reports: Dict[str, NodeReport],
        bindings: Dict[str, str],
    ) -> PodReport:
        self._node_reports = node_reports
        binding = self.resolve_binding(pod, bindings)
        if binding is not None and binding not in node_reports:
            self.warnings.append(
                "Pod %s 的调度绑定指向不存在的节点 '%s'" % (pod.key, binding)
            )

        current_node = self.scenario.nodes.get(binding) if binding else None
        current_report = node_reports.get(binding) if binding else None

        current_checks: List[Check] = []
        if current_report is not None:
            current_checks.extend(current_report.checks)
        if current_node is not None:
            current_checks.extend(self.schedule_checks(pod, current_node))

        volume_findings, volume_blocked = self.evaluate_volumes(pod, self.target_rc)
        signals = self.evaluate_events(pod)
        fatal_signals = [s for s in signals if s.severity == "fatal"]

        available_nodes: List[str] = []
        future_nodes: List[str] = []
        for node in sorted(self.scenario.nodes.values(), key=lambda item: item.name):
            report = node_reports[node.name]
            constraints_ok = self.constraints_match(pod, node)
            if (
                report.target_compatible
                and not node.unschedulable
                and constraints_ok
            ):
                available_nodes.append(node.name)
            elif (
                self.options.include_upgrade_projection
                and report.projected_compatible
                and constraints_ok
            ):
                future_nodes.append(node.name)

        fallback_nodes, fallback_volume_blocked = self.fallback_candidates(pod)
        rollback_viable = bool(fallback_nodes) and not fallback_volume_blocked

        reasons: List[str] = []
        is_target_pod = pod.runtime_class == self.target_name
        phase = self._classify_phase(
            pod=pod,
            is_target_pod=is_target_pod,
            binding=binding,
            current_report=current_report,
            volume_blocked=volume_blocked,
            fatal_signal_count=len(fatal_signals),
            available_nodes=available_nodes,
            future_nodes=future_nodes,
            fallback_nodes=fallback_nodes,
            rollback_viable=rollback_viable,
            reasons=reasons,
            signals=signals,
        )

        return PodReport(
            key=pod.key,
            namespace=pod.namespace,
            name=pod.name,
            input_phase=pod.phase,
            spec_runtime_class=pod.runtime_class,
            target_runtime_class=self.target_name,
            migration_phase=phase,
            current_node=binding,
            current_node_compatible=(
                current_report.target_compatible if current_report else None
            ),
            available_nodes=available_nodes,
            future_available_nodes=future_nodes,
            volume_blocked=volume_blocked,
            volume_findings=volume_findings,
            failure_signals=signals,
            current_node_checks=current_checks,
            reasons=reasons,
            critical=pod.critical,
            priority=pod.priority,
        )

    def _classify_phase(
        self,
        pod: PodTemplate,
        is_target_pod: bool,
        binding: Optional[str],
        current_report: Optional[NodeReport],
        volume_blocked: bool,
        fatal_signal_count: int,
        available_nodes: List[str],
        future_nodes: List[str],
        fallback_nodes: List[str],
        rollback_viable: bool,
        reasons: List[str],
        signals: List[FailureSignal],
    ) -> str:
        if pod.phase == "Succeeded":
            reasons.append("Pod phase=Succeeded，仅记录迁移分析结果")
            return C.PHASE_COMPLETED

        if volume_blocked:
            reasons.append(
                "目标 RuntimeClass %s 下存在不兼容卷，卷问题在所有节点上相同，"
                "需先处理卷或回滚 runc" % self.target_name
            )
            return C.PHASE_BLOCKED_VOLUME

        if is_target_pod:
            if binding is None:
                if available_nodes:
                    reasons.append(
                        "Pod 模板已指定目标 RC %s 但尚无调度绑定，当前存在可用节点: %s"
                        % (self.target_name, ", ".join(available_nodes))
                    )
                    return C.PHASE_AWAITING_SCHEDULING
                reasons.append("目标 RC Pod 未绑定节点且集群无可用 Kata 节点")
                return C.PHASE_BLOCKED_NO_NODE

            if current_report is None:
                reasons.append("调度绑定节点 '%s' 不存在于节点输入中" % binding)
                return C.PHASE_BLOCKED_NO_NODE

            if not current_report.target_compatible:
                for check in current_report.checks:
                    if (
                        check.severity == C.SEVERITY_BLOCKING
                        and check.category in (C.CATEGORY_FEATURE, C.CATEGORY_RUNTIME)
                    ):
                        reasons.append(check.message)
                if available_nodes:
                    reasons.append(
                        "存在 %d 个通过全部闸门的替代 Kata 节点: %s；"
                        "该 Pod 属于错误调度，应驱逐/重建后重调度"
                        % (len(available_nodes), ", ".join(available_nodes))
                    )
                    return C.PHASE_ERRONEOUS_SCHEDULE
                if rollback_viable:
                    reasons.append(
                        "集群当前没有可用 Kata 节点；回滚到 %s 可调度到 runc 节点: %s"
                        % (self.fallback_name, ", ".join(fallback_nodes))
                    )
                    return C.PHASE_ROLLBACK_REQUIRED
                reasons.append(
                    "无可用 Kata 节点，且 runc 回滚路径不可行（fallback 节点=%s）"
                    % (", ".join(fallback_nodes) or "<none>")
                )
                return C.PHASE_BLOCKED_NO_NODE

            if fatal_signal_count >= self.options.min_fatal_signals:
                reasons.append(
                    "当前节点静态能力/handler 均满足，但事件匹配到 %d 条致命运行时"
                    "信号，属于运行时能力差异或 Kata 启动失败，建议回滚"
                    % fatal_signal_count
                )
                for signal in signals:
                    if signal.severity == "fatal":
                        reasons.append(
                            "事件 %s/%s: %s"
                            % (signal.reason or signal.signature_id,
                               signal.signature_id, signal.matched)
                        )
                return C.PHASE_ROLLBACK_REQUIRED

            reasons.append(
                "Pod 已运行在目标 RC %s，当前节点特性、handler、卷与调度约束均通过"
                % self.target_name
            )
            return C.PHASE_HEALTHY_KATA

        # Old pod still on the fallback (runc) RuntimeClass.
        if available_nodes:
            reasons.append(
                "Pod 仍使用旧 RC '%s'；%d 个节点可运行目标 %s 且卷兼容"
                % (pod.runtime_class, len(available_nodes), self.target_name)
            )
            if binding and binding in available_nodes:
                reasons.append(
                    "当前节点 %s 同时注册了 %s，可在同节点重建完成迁移"
                    % (binding, self.target_name)
                )
            return C.PHASE_READY_TO_MIGRATE

        if future_nodes and self.options.include_upgrade_projection:
            reasons.append(
                "当前没有可调度的 Kata 节点；若完成部分节点升级，投影可用节点: %s"
                % ", ".join(future_nodes)
            )
            return C.PHASE_WAIT_NODE_UPGRADE

        reasons.append(
            "集群中既无当前可用 Kata 节点，也无升级后可满足硬件前提的节点"
        )
        return C.PHASE_BLOCKED_NO_NODE

    # -- report assembly ----------------------------------------------------

    def build_erroneous(
        self, pod: PodTemplate, report: PodReport, node_reports: Dict[str, NodeReport]
    ) -> ErroneousSchedule:
        node_name = report.current_node or ""
        node_report = node_reports.get(node_name)
        codes: List[str] = []
        reasons: List[str] = []
        if node_report is None:
            codes.append(C.CODE_NODE_NOT_FOUND)
            reasons.append("调度节点 '%s' 不存在" % node_name)
        else:
            for check in node_report.checks:
                if check.severity == C.SEVERITY_BLOCKING and check.category in (
                    C.CATEGORY_FEATURE,
                    C.CATEGORY_RUNTIME,
                ):
                    codes.append(check.code)
                    reasons.append(check.message)
        return ErroneousSchedule(
            pod=pod.key,
            namespace=pod.namespace,
            name=pod.name,
            node=node_name,
            spec_runtime_class=pod.runtime_class,
            target_runtime_class=self.target_name,
            migration_phase=report.migration_phase,
            volume_blocked=report.volume_blocked,
            alternative_nodes=list(report.available_nodes),
            check_codes=codes,
            reasons=reasons,
        )

    def build_blocked(self, report: PodReport) -> Optional[BlockedPod]:
        if report.migration_phase == C.PHASE_BLOCKED_VOLUME:
            action = "修复不兼容卷类型/volumeMode（替换为 CSI 等受支持类型）后重跑校验；" \
                     "若业务需立即恢复，先回滚 runc"
            blockers = [
                check.message
                for finding in report.volume_findings
                for check in finding.checks
                if check.severity == C.SEVERITY_BLOCKING
            ]
        elif report.migration_phase == C.PHASE_BLOCKED_NO_NODE:
            action = "升级/新增具备 KVM 与 kata handler 的节点，或调整 nodeSelector/污点"
            blockers = list(report.reasons)
        elif report.migration_phase == C.PHASE_ROLLBACK_REQUIRED:
            action = "按恢复顺序将 Pod 回滚到 %s" % self.fallback_name
            blockers = list(report.reasons)
        elif report.migration_phase == C.PHASE_WAIT_NODE_UPGRADE:
            action = "先执行 stage4 节点升级/解封，再迁移该 Pod"
            blockers = list(report.reasons)
        else:
            return None
        return BlockedPod(
            pod=report.key,
            migration_phase=report.migration_phase,
            blockers=blockers or list(report.reasons),
            recommended_action=action,
        )

    def _pod_urgency_key(self, pod: PodTemplate, signal_count: int) -> Tuple[Any, ...]:
        return (
            0 if pod.critical else 1,
            -int(pod.priority),
            -int(signal_count),
            pod.key,
        )

    def build_pod_actions(
        self,
        pod: PodTemplate,
        report: PodReport,
        node_action_refs: Dict[str, str],
    ) -> List[_ActionSpec]:
        specs: List[_ActionSpec] = []
        key = pod.key
        signal_count = len(report.failure_signals)
        urgency = self._pod_urgency_key(pod, signal_count)
        fallback_nodes, fallback_volume_blocked = self.fallback_candidates(pod)
        rollback_viable = bool(fallback_nodes) and not fallback_volume_blocked

        # Stage 1: rollback failed / un-runnable Kata pods.
        needs_rollback = report.migration_phase == C.PHASE_ROLLBACK_REQUIRED or (
            report.migration_phase == C.PHASE_BLOCKED_VOLUME
            and pod.runtime_class == self.target_name
            and rollback_viable
        )
        if needs_rollback:
            reasons = [r for r in report.reasons if r]
            specs.append(
                _ActionSpec(
                    stage=C.STAGE_ROLLBACK,
                    action=C.ACTION_ROLLBACK_POD,
                    target=key,
                    ref="rollback_pod:%s" % key,
                    sort_key=urgency,
                    reason=(
                        "Pod 已使用 Kata RC 但无法稳定启动："
                        + (reasons[0] if reasons else report.migration_phase)
                    ),
                    details={
                        "namespace": pod.namespace,
                        "name": pod.name,
                        "from_runtime_class": self.target_name,
                        "to_runtime_class": self.fallback_name,
                        "current_node": report.current_node,
                        "fallback_nodes": fallback_nodes,
                        "failure_signals": [
                            signal.to_dict() for signal in report.failure_signals
                        ],
                        "volume_blocked": report.volume_blocked,
                    },
                    suggested_command=(
                        "kubectl -n %s delete pod %s --ignore-not-found"
                        % (pod.namespace, pod.name)
                    ),
                    steps=[
                        "先将工作负载模板（Deployment/StatefulSet/DaemonSet/裸 Pod 清单）"
                        "的 spec.runtimeClassName 从 '%s' 改回 '%s' 并发布"
                        % (self.target_name, self.fallback_name),
                        "删除卡在 Kata 上的 Pod；RuntimeClass 不可变，需由控制器按新模板重建",
                        "确认重建后的 Pod 调度到 runc 兼容节点（候选: %s）"
                        % (", ".join(fallback_nodes) or "<无>"),
                        "观察 Pod 事件与业务探针，确认回滚恢复后再规划重新迁移",
                    ],
                )
            )

        # Stage 2: reschedule misplaced target-RC pods onto capable nodes.
        if report.migration_phase == C.PHASE_ERRONEOUS_SCHEDULE:
            specs.append(
                _ActionSpec(
                    stage=C.STAGE_RESCHEDULE,
                    action=C.ACTION_RESCHEDULE_POD,
                    target=key,
                    ref="reschedule_pod:%s" % key,
                    sort_key=urgency,
                    reason=(
                        "Pod 使用目标 RC '%s' 但绑定节点 %s 不满足 handler/特性闸门；"
                        "存在可用节点 %s"
                        % (
                            self.target_name,
                            report.current_node,
                            ", ".join(report.available_nodes),
                        )
                    ),
                    details={
                        "namespace": pod.namespace,
                        "name": pod.name,
                        "current_node": report.current_node,
                        "candidate_nodes": report.available_nodes,
                        "check_codes": [
                            check.code
                            for check in report.current_node_checks
                            if check.severity == C.SEVERITY_BLOCKING
                        ],
                    },
                    suggested_command=(
                        "kubectl -n %s evict pod/%s   # 或 kubectl delete pod %s"
                        % (pod.namespace, pod.name, pod.name)
                    ),
                    steps=[
                        "确认候选节点 %s 已就绪且无污点/选择器冲突"
                        % ", ".join(report.available_nodes),
                        "驱逐或删除错误调度的 Pod，由调度器重新放置到兼容节点",
                        "检查新 Pod 的 RuntimeClass、节点与事件，确认 Sandbox 正常创建",
                        "若重调度后仍出现运行时致命事件，转入 stage1 回滚",
                    ],
                )
            )
        elif report.migration_phase == C.PHASE_AWAITING_SCHEDULING:
            specs.append(
                _ActionSpec(
                    stage=C.STAGE_RESCHEDULE,
                    action=C.ACTION_SCHEDULE_POD,
                    target=key,
                    ref="schedule_pod:%s" % key,
                    sort_key=urgency,
                    reason="目标 RC Pod 尚未绑定节点，存在可用 Kata 节点",
                    details={"candidate_nodes": report.available_nodes},
                    suggested_command="kubectl -n %s get pod %s -o wide"
                    % (pod.namespace, pod.name),
                    steps=[
                        "查看 Pod Pending 事件与调度器日志",
                        "必要时删除重建 Pod 触发重新调度",
                    ],
                )
            )

        # Stage 3: volume remediation.
        if report.migration_phase == C.PHASE_BLOCKED_VOLUME:
            incompatible = []
            for finding in report.volume_findings:
                blocking = [
                    check for check in finding.checks
                    if check.severity == C.SEVERITY_BLOCKING
                ]
                if blocking:
                    incompatible.append(
                        {
                            "pod_volume": finding.pod_volume,
                            "volume_type": finding.volume_type,
                            "checks": [check.to_dict() for check in blocking],
                        }
                    )
            specs.append(
                _ActionSpec(
                    stage=C.STAGE_VOLUME_FIX,
                    action=C.ACTION_FIX_VOLUME,
                    target=key,
                    ref="fix_volume:%s" % key,
                    sort_key=(pod.key,),
                    reason="Pod 存在目标 Kata handler 不兼容的卷类型或卷模式",
                    details={"namespace": pod.namespace, "incompatible_volumes": incompatible},
                    steps=[
                        "将 in-tree/FlexVolume 替换为对应 CSI 驱动，或改用 handler 支持的卷类型",
                        "若为 Block 模式且 handler 不支持 block_volume，改为 Filesystem 或更换 handler",
                        "更新工作负载模板中的卷定义并发布，然后重新运行本校验器",
                        "若业务要求立即恢复，先执行 stage1 回滚到 runc",
                    ],
                )
            )

        # Stage 5: migrate old runc pods (after node upgrades when needed).
        if report.migration_phase in (
            C.PHASE_READY_TO_MIGRATE,
            C.PHASE_WAIT_NODE_UPGRADE,
        ):
            deps: List[str] = []
            if report.migration_phase == C.PHASE_WAIT_NODE_UPGRADE:
                for node_name in report.future_available_nodes:
                    ref = node_action_refs.get(node_name)
                    if ref:
                        deps.append(ref)
            specs.append(
                _ActionSpec(
                    stage=C.STAGE_MIGRATE,
                    action=C.ACTION_MIGRATE_POD,
                    target=key,
                    ref="migrate_pod:%s" % key,
                    sort_key=urgency,
                    reason=(
                        "旧 runc Pod 具备迁移条件"
                        if report.migration_phase == C.PHASE_READY_TO_MIGRATE
                        else "节点升级完成后该 Pod 可迁移"
                    ),
                    details={
                        "namespace": pod.namespace,
                        "name": pod.name,
                        "from_runtime_class": pod.runtime_class,
                        "to_runtime_class": self.target_name,
                        "available_nodes": report.available_nodes,
                        "future_available_nodes": report.future_available_nodes,
                    },
                    suggested_command=(
                        "先在工作负载模板设置 spec.runtimeClassName=%s 并发布，"
                        "再执行 kubectl -n %s delete pod %s 触发重建"
                        % (self.target_name, pod.namespace, pod.name)
                    ),
                    steps=[
                        "在工作负载模板中将 spec.runtimeClassName 改为 '%s'"
                        % self.target_name,
                        "滚动发布并确认新 Pod 调度到 %s"
                        % (", ".join(report.available_nodes)
                           or ", ".join(report.future_available_nodes) or "<待升级节点>"),
                        "验证 Sandbox、卷挂载与业务探针",
                    ],
                    deps_refs=deps,
                )
            )
        return specs

    def build_node_action_specs(
        self,
        node_reports: Dict[str, NodeReport],
        pod_reports: List[PodReport],
    ) -> Tuple[List[_ActionSpec], Dict[str, str]]:
        specs: List[_ActionSpec] = []
        refs: Dict[str, str] = {}
        for node in sorted(self.scenario.nodes.values(), key=lambda item: item.name):
            report = node_reports[node.name]
            dependents = [
                pod.key
                for pod in pod_reports
                if node.name in pod.future_available_nodes
                or pod.current_node == node.name
            ]

            if report.hardware_blockers:
                ref = "exclude_node:%s" % node.name
                refs[node.name] = ref
                specs.append(
                    _ActionSpec(
                        stage=C.STAGE_NODE_UPGRADE,
                        action=C.ACTION_EXCLUDE_NODE,
                        target=node.name,
                        ref=ref,
                        sort_key=(1, node.name),
                        reason=(
                            "节点缺少硬件虚拟化特性 %s，软件升级无法使其运行 Kata，"
                            "应从迁移候选池排除" % ", ".join(report.hardware_blockers)
                        ),
                        details={
                            "hardware_blockers": report.hardware_blockers,
                            "dependent_pods": dependents,
                        },
                        steps=[
                            "在 BIOS/云控制台启用 VT-x/AMD-V 或更换支持嵌套虚拟化的机型",
                            "在完成硬件修复前，通过污点/标签将该节点排除出 Kata 调度池",
                            "保持其 runc 角色，避免目标 RC Pod 被调度上来",
                        ],
                    )
                )
                continue

            needs_install = not report.target_compatible and report.software_gaps
            needs_uncordon = node.unschedulable and report.target_compatible
            if not needs_install and not needs_uncordon:
                continue

            ref = "upgrade_node:%s" % node.name
            refs[node.name] = ref
            kind = "uncordon_verify" if needs_uncordon and not needs_install else "install_runtime"
            steps: List[str] = []
            if any(gap.startswith("handler:") for gap in report.software_gaps):
                steps.append(
                    "安装 kata-containers/runtime 包，并在 containerd 配置中注册 handler "
                    "'%s'（[plugins.\"io.containerd.grpc.v1.cri\".containerd.runtimes.%s]）"
                    % (self.target_rc.handler, self.target_rc.handler)
                )
                steps.append("重启 containerd 与 kubelet，并验证 `ctr`/`kata-runtime` 可用")
            kernel_gaps = [g for g in report.software_gaps if g.startswith("kernel.")]
            if kernel_gaps:
                steps.append(
                    "加载所需内核模块（如 kvm_intel/kvm_amd、%s）并确认 /dev/kvm 与权限"
                    % ", ".join(kernel_gaps)
                )
            runtime_gaps = [
                g for g in report.software_gaps
                if g.startswith("runtime.") or g.startswith("kata.")
            ]
            if runtime_gaps:
                steps.append("补齐运行时特性/二进制: %s" % ", ".join(runtime_gaps))
            if node.unschedulable:
                steps.append("升级与验证完成后执行 `kubectl uncordon %s` 恢复调度" % node.name)
            if not steps:
                steps.append("核对节点运行时与特性后恢复调度")
            steps.append("重跑本校验器，确认节点 target_compatible=true 后再放行迁移")

            specs.append(
                _ActionSpec(
                    stage=C.STAGE_NODE_UPGRADE,
                    action=C.ACTION_UPGRADE_NODE,
                    target=node.name,
                    ref=ref,
                    sort_key=(0, 0 if dependents else 1, -len(dependents), node.name),
                    reason=(
                        "节点处于部分升级状态：软件缺口 %s"
                        % ", ".join(report.software_gaps)
                        if report.software_gaps
                        else "节点已具备目标能力但处于 cordon/升级中，需要解封并验证"
                    ),
                    details={
                        "kind": kind,
                        "upgrade_state": node.upgrade_state,
                        "unschedulable": node.unschedulable,
                        "missing_features": [
                            f for f in self.target_rc.required_features
                            if f not in node.features
                        ],
                        "software_gaps": report.software_gaps,
                        "handlers": list(node.handlers),
                        "dependent_pods": dependents,
                    },
                    suggested_command=(
                        "kubectl uncordon %s" % node.name if node.unschedulable else None
                    ),
                    steps=steps,
                )
            )
        return specs, refs

    def assemble_actions(self, specs: List[_ActionSpec]) -> List[RecoveryAction]:
        ordered = sorted(specs, key=lambda spec: (spec.stage, spec.sort_key))
        ref_to_id: Dict[str, str] = {}
        for index, spec in enumerate(ordered, start=1):
            ref_to_id[spec.ref] = "A%03d" % index

        actions: List[RecoveryAction] = []
        for index, spec in enumerate(ordered, start=1):
            depends_on = [
                ref_to_id[dep_ref]
                for dep_ref in spec.deps_refs
                if dep_ref in ref_to_id
            ]
            actions.append(
                RecoveryAction(
                    id="A%03d" % index,
                    stage=spec.stage,
                    stage_name=C.STAGE_NAMES[spec.stage],
                    sequence=index,
                    action=spec.action,
                    target=spec.target,
                    reason=spec.reason,
                    details=spec.details,
                    suggested_command=spec.suggested_command,
                    steps=spec.steps,
                    depends_on=depends_on,
                )
            )
        return actions

    # -- entry point --------------------------------------------------------

    def validate(self) -> MigrationReport:
        node_reports: Dict[str, NodeReport] = {
            name: self.evaluate_node(node)
            for name, node in self.scenario.nodes.items()
        }
        self._node_reports = node_reports
        bindings = self.build_bindings()

        pod_reports: List[PodReport] = []
        erroneous: List[ErroneousSchedule] = []
        blocked: List[BlockedPod] = []
        pod_specs: List[_ActionSpec] = []

        for pod in self.scenario.pods:
            report = self.analyze_pod(pod, node_reports, bindings)
            pod_reports.append(report)

            if report.migration_phase != C.PHASE_COMPLETED:
                if self._is_erroneous(pod, report, node_reports):
                    erroneous.append(self.build_erroneous(pod, report, node_reports))
                blocked_item = self.build_blocked(report)
                if blocked_item is not None:
                    blocked.append(blocked_item)

        node_specs, node_action_refs = self.build_node_action_specs(
            node_reports, pod_reports
        )
        for pod, report in zip(self.scenario.pods, pod_reports):
            pod_specs.extend(self.build_pod_actions(pod, report, node_action_refs))

        actions = self.assemble_actions(pod_specs + node_specs)
        rollback_candidates = [
            action.target
            for action in actions
            if action.action == C.ACTION_ROLLBACK_POD
        ]

        phase_counts: Dict[str, int] = {}
        for report in pod_reports:
            phase_counts[report.migration_phase] = (
                phase_counts.get(report.migration_phase, 0) + 1
            )
        actions_by_stage: Dict[str, int] = {}
        for action in actions:
            name = C.STAGE_NAMES.get(action.stage, str(action.stage))
            actions_by_stage[name] = actions_by_stage.get(name, 0) + 1

        summary = {
            "target_runtime_class": self.target_name,
            "fallback_runtime_class": self.fallback_name,
            "nodes_total": len(node_reports),
            "nodes_kata_ready": sum(
                1 for report in node_reports.values() if report.target_compatible
            ),
            "nodes_upgradeable": sum(
                1 for report in node_reports.values() if report.upgradeable
            ),
            "nodes_hardware_incompatible": sum(
                1 for report in node_reports.values() if report.hardware_blockers
            ),
            "pods_total": len(pod_reports),
            "phases": phase_counts,
            "erroneous_schedules": len(erroneous),
            "blocked_pods": len(blocked),
            "rollback_candidates": len(rollback_candidates),
            "recovery_actions": len(actions),
            "actions_by_stage": actions_by_stage,
        }

        return MigrationReport(
            target_runtime_class=self.target_name,
            fallback_runtime_class=self.fallback_name,
            summary=summary,
            nodes=[node_reports[name] for name in sorted(node_reports)],
            pods=pod_reports,
            erroneous_schedules=erroneous,
            blocked_pods=blocked,
            rollback_candidates=rollback_candidates,
            recovery_order=actions,
            warnings=sorted(set(self.warnings)),
        )

    def _is_erroneous(
        self,
        pod: PodTemplate,
        report: PodReport,
        node_reports: Dict[str, NodeReport],
    ) -> bool:
        if pod.runtime_class != self.target_name:
            return False
        node_name = report.current_node
        if not node_name:
            return False
        node_report = node_reports.get(node_name)
        if node_report is None:
            return True
        return not node_report.target_compatible


def validate_scenario(
    scenario: MigrationScenario,
    options: Optional[ValidationOptions] = None,
) -> MigrationReport:
    """Convenience entry point: validate a loaded scenario."""
    return MigrationValidator(scenario, options).validate()
