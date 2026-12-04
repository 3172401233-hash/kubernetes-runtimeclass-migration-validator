"""Built-in policy catalogs.

The catalog encodes the domain knowledge used by the validator:

* which node features are hardware-backed versus fixable by a node upgrade;
* default volume-type compatibility for Kata-style handlers (a VM boundary
  means host directories are shared through virtio-fs and block volumes need
  block capability);
* Kubernetes event signatures that reveal Kata startup / capability failures.

Every entry can be overridden or extended by the scenario JSON, so the
validator stays data-driven and does not talk to a cluster.
"""

import re
from typing import List, Optional, Tuple

from .constants import (
    CATEGORY_FEATURE,
    CATEGORY_RUNTIME,
    CATEGORY_VOLUME,
)
from .models import EventSignature, VolumeRule


# Feature kinds -------------------------------------------------------------
# "hardware": missing flags/devices cannot be fixed by rolling out software.
# "kernel":   kernel module / KVM plumbing, usually fixable on the node.
# "runtime":  userspace runtime / handler registration, fixed by upgrade.
HARDWARE_FEATURE_PREFIXES = ("cpu.", "device.")
HARDWARE_FEATURE_EXACT = {
    "cpu.vmx",
    "cpu.svm",
    "cpu.flags.vmx",
    "cpu.flags.svm",
    "device.kvm",
    "hardware.virtualization",
}
KERNEL_FEATURE_PREFIXES = ("kernel.",)
RUNTIME_FEATURE_PREFIXES = ("runtime.", "kata.", "containerd.")


def feature_kind(feature: str) -> str:
    """Classify a node feature as ``hardware``, ``kernel`` or ``runtime``."""
    name = (feature or "").strip().lower()
    if name in HARDWARE_FEATURE_EXACT or name.startswith(HARDWARE_FEATURE_PREFIXES):
        return "hardware"
    if name.startswith(KERNEL_FEATURE_PREFIXES):
        return "kernel"
    if name.startswith(RUNTIME_FEATURE_PREFIXES):
        return "runtime"
    return "runtime"


def is_hardware_feature(feature: str) -> bool:
    return feature_kind(feature) == "hardware"


# Default volume rules ------------------------------------------------------
# Capability names understood by the validator:
#   shared_fs     - host directories can be shared into the guest (virtio-fs/9p)
#   block_volume  - block-mode volumes can be attached (virtio-block)
#   kvm           - KVM virtualization is available to the handler

_SHARED_FS = ["shared_fs"]


def _rule(
    volume_type: str,
    supported: bool = True,
    requires: Optional[List[str]] = None,
    reason: str = "",
) -> VolumeRule:
    return VolumeRule(
        volume_type=volume_type,
        supported=supported,
        requires_capabilities=list(requires or []),
        reason=reason,
    )


DEFAULT_VOLUME_RULES: dict = {
    # Kubernetes-managed, kubelet-prepared files / tmpfs.
    "emptyDir": _rule("emptyDir"),
    "configMap": _rule("configMap"),
    "secret": _rule("secret"),
    "projected": _rule("projected"),
    "downwardAPI": _rule("downwardAPI"),
    "serviceAccount": _rule("serviceAccount"),
    "configMapRef": _rule("configMapRef"),
    # Host-backed directories need a shared-filesystem path into the VM.
    "hostPath": _rule(
        "hostPath",
        requires=_SHARED_FS,
        reason="hostPath 目录需要 handler 声明 shared_fs（virtio-fs/9p）能力",
    ),
    "local": _rule(
        "local",
        requires=_SHARED_FS,
        reason="local 卷是节点本地目录，需要 shared_fs 能力共享进 Kata 虚拟机",
    ),
    # Network filesystems are mounted on the host and shared in.
    "nfs": _rule(
        "nfs",
        requires=_SHARED_FS,
        reason="NFS 卷先在宿主机挂载再共享，需要 shared_fs 能力",
    ),
    "cephfs": _rule(
        "cephfs",
        requires=_SHARED_FS,
        reason="CephFS 卷需要宿主机挂载后通过 shared_fs 共享给 Kata",
    ),
    "glusterfs": _rule(
        "glusterfs",
        requires=_SHARED_FS,
        reason="GlusterFS 卷需要 shared_fs 能力",
    ),
    "azureFile": _rule(
        "azureFile",
        requires=_SHARED_FS,
        reason="azureFile 是文件系统卷，需要 shared_fs 能力",
    ),
    # CSI is the preferred migration target and works with Kata.
    "csi": _rule("csi"),
    "persistentVolumeClaim": _rule("persistentVolumeClaim"),
    # Block / raw-device style volumes rely on block attachment; the
    # volumeMode=Block gate in the validator enforces block_volume too.
    "rbd": _rule("rbd"),
    "iscsi": _rule("iscsi"),
    "fc": _rule("fc"),
    "portworxVolume": _rule("portworxVolume"),
    "storageos": _rule("storageos"),
    # In-tree / deprecated plugins are the classic Kata migration blockers:
    # they are implemented inside kubelet / legacy tree and do not expose the
    # CSI/block paths Kata expects. Migrate them to CSI first.
    "awsElasticBlockStore": _rule(
        "awsElasticBlockStore",
        supported=False,
        reason="in-tree awsElasticBlockStore 插件不受该 Kata handler 支持，请迁移到 AWS EBS CSI",
    ),
    "gcePersistentDisk": _rule(
        "gcePersistentDisk",
        supported=False,
        reason="in-tree gcePersistentDisk 插件不受该 Kata handler 支持，请迁移到 GCE PD CSI",
    ),
    "azureDisk": _rule(
        "azureDisk",
        supported=False,
        reason="in-tree azureDisk 插件不受该 Kata handler 支持，请迁移到 Azure Disk CSI",
    ),
    "vsphereVolume": _rule(
        "vsphereVolume",
        supported=False,
        reason="in-tree vsphereVolume 插件不受该 Kata handler 支持，请迁移到 vSphere CSI",
    ),
    "flexVolume": _rule(
        "flexVolume",
        supported=False,
        reason="FlexVolume 已废弃且该 Kata handler 不支持，请替换为对应的 CSI 驱动",
    ),
    "quobyte": _rule(
        "quobyte",
        supported=False,
        reason="in-tree quobyte 卷插件不受该 Kata handler 支持，请使用 CSI",
    ),
}


def resolve_volume_rule(
    volume_type: str,
    explicit_rules: dict,
    default_supported: bool = True,
) -> Tuple[Optional[VolumeRule], str]:
    """Resolve the rule for a volume type.

    Returns ``(rule, source)`` where source is ``explicit``, ``catalog`` or
    ``policy``. ``rule`` is ``None`` when the type is unknown and the handler
    policy allows unknown types (the caller emits a warning).
    """
    if volume_type in explicit_rules:
        return explicit_rules[volume_type], "explicit"
    if volume_type in DEFAULT_VOLUME_RULES:
        return DEFAULT_VOLUME_RULES[volume_type], "catalog"
    if default_supported:
        return None, "policy"
    return (
        VolumeRule(
            volume_type=volume_type,
            supported=False,
            reason="RuntimeClass 配置 default_volume_supported=false，拒绝未知卷类型",
        ),
        "policy",
    )


# Default event signatures --------------------------------------------------
DEFAULT_EVENT_SIGNATURES: List[EventSignature] = [
    EventSignature(
        signature_id="runtime_handler_missing",
        category=CATEGORY_RUNTIME,
        severity="fatal",
        reasons=["FailedCreatePodSandBox", "RuntimeClassFailed", "RuntimeClassNotSupported"],
        patterns=[
            r"runtime handler[\"' ]+[a-z0-9_.-]+",
            r"unknown runtime",
            r"no such handler",
            r"no handler for",
            r"runtimeclass[^\n]{0,80}(not|unsupported|unknown|missing)",
            r"handler[^\n]{0,80}(not found|not registered|not supported)",
            r"failed to find runtime",
        ],
        description="节点缺少/未注册目标 RuntimeClass handler（部分升级节点）",
    ),
    EventSignature(
        signature_id="kvm_capability_failure",
        category=CATEGORY_FEATURE,
        severity="fatal",
        reasons=["FailedCreatePodSandBox", "FailedStartPod"],
        patterns=[
            r"/dev/kvm",
            r"kvm[_ ]?(permission|denied|not found|unavailable|error)",
            r"virtualization (is )?(disabled|not enabled|unavailable)",
            r"\bvmx\b",
            r"\bsvm\b",
            r"hardware virtualization",
            r"qemu[^\n]{0,60}(kvm|acceleration)",
        ],
        description="KVM/硬件虚拟化能力缺失或运行时权限不足",
    ),
    EventSignature(
        signature_id="volume_mount_failure",
        category=CATEGORY_VOLUME,
        severity="fatal",
        reasons=[
            "FailedMount",
            "FailedAttachVolume",
            "MountVolumeFailed",
            "FailedMapVolume",
        ],
        patterns=[
            r"mountvolume",
            r"mount volume",
            r"volume[^\n]{0,80}(unsupported|not supported|failed|error)",
            r"failed to mount",
            r"cannot mount",
            r"flexvolume",
        ],
        description="卷挂载失败或卷类型/模式不被运行时支持",
    ),
    EventSignature(
        signature_id="sandbox_create_failed",
        category="sandbox",
        severity="fatal",
        reasons=[
            "FailedCreatePodSandBox",
            "FailedCreatePodContainer",
            "FailedStartPod",
        ],
        patterns=[
            r"create pod sandbox",
            r"failed to create (pod )?sandbox",
            r"sandbox[^\n]{0,80}(failed|error|timeout)",
            r"kata[^\n]{0,80}(failed|error|panic)",
        ],
        description="Kata Pod Sandbox 创建/启动失败",
    ),
]


_COMPILED_CACHE: dict = {}


def _compile(pattern: str) -> "re.Pattern":
    if pattern not in _COMPILED_CACHE:
        _COMPILED_CACHE[pattern] = re.compile(pattern, re.IGNORECASE)
    return _COMPILED_CACHE[pattern]


def match_event(event: "EventRecord", signatures: List[EventSignature]):
    """Classify an event into a signature plus the matched text.

    Message-pattern matches are tried first across all signatures because a
    generic reason like ``FailedCreatePodSandBox`` is shared by every Kata
    failure class. Reason matching is only used as a fallback when the
    message carries no recognizable pattern.
    """
    reason_lower = (event.reason or "").strip().lower()
    message_lower = (event.message or "").lower()

    # Pass 1: specific message patterns, signatures ordered by specificity.
    for signature in signatures:
        for pattern in signature.patterns:
            match = _compile(pattern).search(message_lower)
            if match:
                return signature, match.group(0)

    # Pass 2: reason-only fallback.
    for signature in signatures:
        reason_hit = any(
            reason_lower == str(item).strip().lower() for item in signature.reasons
        )
        if reason_hit:
            return signature, event.reason or signature.signature_id
    return None
