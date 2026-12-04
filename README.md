# Kubernetes RuntimeClass 迁移校验器（runc → Kata）

一个**纯 Python 标准库**实现的离线迁移校验器：输入 RuntimeClass handler、节点
feature、Pod 模板、卷、调度记录和事件快照，计算每个 Pod 可运行目标 RuntimeClass
（Kata）的节点、迁移阶段，并输出错误调度、阻塞 Pod、回滚候选与有序恢复计划。

> **离线声明**：本工具只读取本地 JSON 快照并做静态规则计算，**不连接 Kubernetes
> API Server、不调用 `kubectl`、不执行任何集群操作**。报告中的 `suggested_command`
> 和步骤均为建议文本，需要运维人员在集群中人工执行。

## 背景与处理的问题

runc 迁移到 Kata（如 `kata-qemu` / `kata-fc`）时，以下三类问题会阻止 Pod 启动：

- **节点能力不足**：缺少 `cpu.vmx`/`cpu.svm`、`/dev/kvm`、KVM 内核模块等虚拟化特性；
- **运行时不支持**：部分节点处于滚动升级中间态，containerd 尚未注册目标 handler
  （节点仍只有 `runc`），或运行时能力存在差异（如事件中 `/dev/kvm: permission denied`）；
- **卷类型/模式不兼容**：in-tree 云盘、FlexVolume 等旧插件，或需要
  `shared_fs`（virtio-fs）/`block_volume`（virtio-block）能力的卷与 handler 不匹配。

此外，部分目标 RC Pod 已经被调度到不支持新 RuntimeClass 的节点上（错误调度），
已经迁移到 Kata 但启动失败的旧 Pod 需要回滚 runc。校验器把这些情况统一建模并给出
带阶段顺序的恢复方案，覆盖“部分节点升级、旧 Pod 回滚、运行时能力差异”。

## 环境与测试

- Python **3.8.2+**（代码只使用 3.8 兼容语法与标准库；已在 Python 3.8.2 与
  Python 3.14 下运行测试），无第三方依赖。
- 运行全部单元测试（题目指定命令）：

```bash
python -m unittest
```

也可以显式发现：

```bash
python -m unittest discover -v
```

测试覆盖：节点能力/handler/污点与选择器（`tests/test_node_capabilities.py`）、
卷类型与 volumeMode/能力闸门（`tests/test_volume_compatibility.py`）、
事件驱动回滚与无替代节点回滚、排序（`tests/test_rollback.py`）、
端到端示例与恢复顺序/依赖（`tests/test_recovery_plan.py`）、CLI 与加载器
（`tests/test_cli_and_loader.py`）、README 契约（`tests/test_readme.py`）。

## 快速开始

```bash
# 文本报告输出到 stdout
python -m kata_migration examples/scenario.json

# 输出机器可读 JSON 到 stdout
python -m kata_migration examples/scenario.json --format json

# 文本报告 + 额外写入完整 JSON 报告
python -m kata_migration examples/scenario.json --json /tmp/migration-report.json

# 也支持目录布局：<目录> 下放置 runtime_classes.json / nodes.json /
# pods.json / volumes.json / scheduling.json / events.json 等分段文件
python -m kata_migration <scenario-dir>
```

退出码：`0` 表示校验完成（报告中可以包含问题）；`2` 表示输入文件/JSON/schema 错误。

`examples/scenario.json` 是一个包含 6 个节点、9 个 Pod、8 条事件的完整样例，
覆盖：健康 Kata Pod、错误调度、事件触发回滚、卷不兼容、PVC/Block 解析、
污点容忍、部分升级节点、硬件不兼容节点和等待升级的 Pod。

## 输入格式

单个 JSON 对象包含六个输入域（外加可选 `options` 与 `event_signatures`）：

| 顶层字段 | 对应输入 | 说明 |
| --- | --- | --- |
| `target_runtime_class` | RuntimeClass handler | 迁移目标 RC 名称，必须在 `runtime_classes` 中定义 |
| `runtime_classes` | RuntimeClass handler | 列表或字典；每个 RC 的 handler、必需 feature、能力与卷规则 |
| `nodes` | 节点 feature | 节点特性、已注册 handlers、标签、污点、cordon 状态、升级状态 |
| `pods` | Pod 模板 | RC、nodeSelector、tolerations、卷引用、优先级/关键标记、绑定节点 |
| `volumes` | 卷 | 卷目录：解析后的后端类型与 `volume_mode`（Filesystem/Block） |
| `scheduling` | 调度 | `pod -> node` 绑定记录（Pod 也可直接用 `scheduled_node`） |
| `events` | 事件 | Kubernetes 事件快照，用于识别 Kata 启动/能力/卷失败信号 |

### RuntimeClass

```json
{
  "name": "kata-qemu",
  "handler": "kata-qemu",
  "runtime_kind": "kata",
  "required_features": ["cpu.vmx", "kernel.kvm", "device.kvm", "runtime.kata-qemu"],
  "capabilities": ["kvm", "block_volume", "shared_fs", "host_path"],
  "default_volume_supported": true,
  "fallback_runtime_class": "runc",
  "volume_rules": {
    "hostPath": {"supported": true, "requires_capabilities": ["shared_fs"], "reason": "..."},
    "flexVolume": {"supported": false, "reason": "请迁移到 CSI"}
  }
}
```

- `capabilities` 是 handler 自身声明的运行时能力；卷规则通过
  `requires_capabilities` 引用它们。
- `volume_rules` 未显式列出的类型使用内置目录策略（`kata_migration/catalog.py`）：
  `configMap/secret/emptyDir/projected/downwardAPI/csi/persistentVolumeClaim` 等放行；
  `hostPath/local/nfs/cephfs/glusterfs/azureFile` 需要 `shared_fs`；
  `awsElasticBlockStore/gcePersistentDisk/azureDisk/vsphereVolume/flexVolume`
  默认拒绝（in-tree/Flex 迁移到 CSI）。未知类型按 `default_volume_supported`
  决定放行（产生 `VOLUME_TYPE_UNKNOWN` 警告）或阻断。
- `runtime_kind: "runc"` 的 RC 不施加卷类型策略（无虚拟机边界，卷由 kubelet/CSI
  挂载进容器），因此回滚到 runc 通常对卷类型是宽容的。

### Node

```json
{
  "name": "node-partial-3",
  "features": ["cpu.vmx", "kernel.kvm", "device.kvm"],
  "handlers": ["runc"],
  "labels": {"zone": "a", "pool": "rolling-a"},
  "taints": [{"key": "dedicated", "value": "kata", "effect": "NoSchedule"}],
  "unschedulable": false,
  "upgrade_state": "partial"
}
```

`upgrade_state` 取 `ready` / `upgrading` / `partial` / `runc_only`（仅作展示与
计划分类，兼容性以 feature/handler 闸门为准）。feature 分类决定升级可行性：

- `cpu.*`、`device.*`（含 `cpu.vmx`、`cpu.svm`、`device.kvm`）视为**硬件前提**，
  缺失则不能靠软件升级变成 Kata 节点，恢复计划生成 `exclude_node`；
- `kernel.*`（如 `kernel.kvm`、`kernel.module_kvm_intel`）与 `runtime.*`、
  `kata.*` 及 handler 注册缺口视为**软件缺口**，可通过节点升级修复，
  投影为“升级后可用节点”并生成 `upgrade_node` 动作。

### Pod / Volume / Scheduling / Event

- Pod 卷条目 `{"name": "data", "type": "persistentVolumeClaim", "volume_ref": "data-pvc"}`
  会通过 `volume_ref` 解析 `volumes` 目录中后端卷的真实 `type` 与 `volume_mode`；
  `volume_mode: "Block"` 要求目标 handler 声明 `block_volume`。
- `scheduling[].pod` 支持 `namespace/name` 或裸 `name`；同一 Pod 的绑定也可写在
  `pods[].scheduled_node`。
- 只有 `type: "Warning"` 的事件参与失败信号匹配；内置签名覆盖
  `runtime_handler_missing`、`kvm_capability_failure`、`volume_mount_failure`、
  `sandbox_create_failed`。消息正则优先、`reason` 兜底，避免通用的
  `FailedCreatePodSandBox` 掩盖具体根因。可用顶层 `event_signatures` 扩展。

目录布局文件名：`runtime_classes.json`、`nodes.json`、`pods.json`、
`volumes.json`、`scheduling.json`、`events.json`、`options.json`
（每个文件可为裸列表，或包一层同名键的对象）。

## 校验与阶段模型

每个 Pod 依次经过：节点 handler 闸门 → 节点 feature 闸门 → cordon 信息 →
`nodeSelector`/污点容忍 → 卷引用/类型/能力/Block 模式闸门 → 事件失败信号，
并对所有节点计算 `available_nodes`（当前可调度且全部通过）与
`future_available_nodes`（完成软件升级投影后可用）。

`migration_phase` 取值：

| 阶段 | 含义 | 主要恢复动作 |
| --- | --- | --- |
| `healthy_kata` | 已在目标 Kata RC、当前节点与卷均通过、无致命事件 | 无 |
| `erroneous_schedule` | 目标 RC Pod 绑定到不支持的节点，但存在替代 Kata 节点 | `reschedule_pod` |
| `rollback_required` | Kata Pod 因事件能力失败，或绑定坏节点且无 Kata 替代、runc 可回滚 | `rollback_pod` |
| `blocked_volume` | 卷类型/模式与目标 handler 不兼容（所有节点相同） | `fix_volume`（目标 RC Pod 同时给回滚） |
| `blocked_no_node` | 集群当前与升级投影后都没有可用 Kata 节点 | 节点/硬件治理 |
| `waiting_node_upgrade` | 旧 runc Pod 暂无可用 Kata 节点，但升级投影后有 | `upgrade_node` + 带依赖的 `migrate_pod` |
| `ready_to_migrate` | 旧 runc Pod 且存在可用 Kata 节点、卷兼容 | `migrate_pod` |
| `awaiting_scheduling` | 目标 RC Pod 尚未绑定但有候选节点 | `schedule_pod` |
| `completed` | Pod phase 为 `Succeeded` | 无 |

## 输出与恢复顺序

JSON 报告顶层包含：`summary`（计数与阶段分布）、`nodes`、`pods`、
`erroneous_schedules`、`blocked_pods`、`rollback_candidates`、
`recovery_order`、`warnings`，并固定带 `"connects_to_kubernetes": false`。

`recovery_order` 是带 `sequence`/`id`（`A001`…）的有序动作，按五个阶段排序，
阶段内按关键程度、优先级、信号数与名称确定性排序；`migrate_pod` 对等待升级的
Pod 通过 `depends_on` 引用对应的 `upgrade_node` 动作：

1. `rollback_pod`：把失败 Kata Pod 的工作负载模板改回 `runc` 并重建
   （RuntimeClass 不可变，需改模板后删 Pod）；
2. `reschedule_pod` / `schedule_pod`：驱逐/重建错误调度 Pod 到候选节点；
3. `fix_volume`：替换不兼容卷类型或调整 `volumeMode`，修复后重跑校验；
4. `upgrade_node` / `exclude_node`：完成部分节点的运行时安装与 handler 注册、
   解封 cordon 节点，或把硬件不兼容节点排除出 Kata 池；
5. `migrate_pod`：把剩余旧 runc Pod 模板切换到 `kata-qemu` 并滚动发布。

## 从真实集群生成输入快照（人工操作）

工具本身不访问集群；可用以下只读命令导出后整理为 scenario JSON：

```bash
kubectl get runtimeclass -o json > runtime_classes.raw.json
kubectl get nodes -o json > nodes.raw.json
kubectl get pods -A -o json > pods.raw.json
kubectl get pv,pvc -A -o json > volumes.raw.json
kubectl get events -A -o json > events.raw.json
```

再按上文 schema 映射 `status.conditions`、`status.nodeInfo`、
`spec.runtimeClassName`、`spec.nodeSelector`、`spec.tolerations`、
`spec.volumes`、`status.phase`、`spec.nodeName` 与事件字段即可。

## 项目结构

```
kata_migration/
  constants.py   # 阶段/错误码/恢复阶段常量
  models.py      # 输入数据模型与 JSON 反序列化
  catalog.py     # 默认卷规则、事件签名、feature 分类、事件匹配
  validator.py   # 核心校验引擎与恢复计划编排
  report.py      # 报告模型、JSON 序列化与中文文本渲染
  scenario.py    # 单文件/目录加载
  cli.py         # 命令行入口
  __main__.py    # python -m kata_migration
examples/scenario.json
tests/           # unittest 测试套件与工厂夹具
```

## 设计原则

- **离线、确定性**：相同输入永远得到相同顺序的报告；不读取环境变量中的集群凭证。
- **数据驱动**：handler 的 feature/能力/卷规则与事件签名均可由输入定义，内置目录
  只是默认策略。
- **根因分层**：节点 feature、runtime handler、调度约束、卷、事件信号分开编码，
  每个结论都带稳定错误码（如 `RUNTIME_HANDLER_UNSUPPORTED`、
  `VOLUME_CAPABILITY_MISSING`），便于自动化消费。
- **不越界**：只输出建议与顺序，不执行任何变更。
