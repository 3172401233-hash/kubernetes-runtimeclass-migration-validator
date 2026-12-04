"""Stable identifiers used by the migration validator.

All codes are plain strings so reports stay readable and stable across
Python versions and can be consumed by downstream tooling.
"""

# --- Migration phases (per pod) -------------------------------------------
PHASE_HEALTHY_KATA = "healthy_kata"
PHASE_ERRONEOUS_SCHEDULE = "erroneous_schedule"
PHASE_ROLLBACK_REQUIRED = "rollback_required"
PHASE_BLOCKED_VOLUME = "blocked_volume"
PHASE_BLOCKED_NO_NODE = "blocked_no_node"
PHASE_WAIT_NODE_UPGRADE = "waiting_node_upgrade"
PHASE_READY_TO_MIGRATE = "ready_to_migrate"
PHASE_AWAITING_SCHEDULING = "awaiting_scheduling"
PHASE_COMPLETED = "completed"

# --- Check / finding codes -------------------------------------------------
CODE_NODE_NOT_FOUND = "NODE_NOT_FOUND"
CODE_NODE_CORDONED = "NODE_CORDONED"
CODE_NODE_FEATURE_MISSING = "NODE_FEATURE_MISSING"
CODE_RUNTIME_HANDLER_UNSUPPORTED = "RUNTIME_HANDLER_UNSUPPORTED"
CODE_NODE_SELECTOR_MISMATCH = "NODE_SELECTOR_MISMATCH"
CODE_NODE_TAINT_UNTOLERATED = "NODE_TAINT_UNTOLERATED"
CODE_VOLUME_REFERENCE_MISSING = "VOLUME_REFERENCE_MISSING"
CODE_VOLUME_SPEC_INVALID = "VOLUME_SPEC_INVALID"
CODE_VOLUME_TYPE_UNSUPPORTED = "VOLUME_TYPE_UNSUPPORTED"
CODE_VOLUME_TYPE_UNKNOWN = "VOLUME_TYPE_UNKNOWN"
CODE_VOLUME_CAPABILITY_MISSING = "VOLUME_CAPABILITY_MISSING"
CODE_VOLUME_BLOCK_MODE_UNSUPPORTED = "VOLUME_BLOCK_MODE_UNSUPPORTED"

# --- Check categories ------------------------------------------------------
CATEGORY_FEATURE = "feature"
CATEGORY_RUNTIME = "runtime"
CATEGORY_SCHEDULE = "schedule"
CATEGORY_VOLUME = "volume"
CATEGORY_EVENT = "event"
CATEGORY_INFO = "info"

SEVERITY_BLOCKING = "blocking"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"

# --- Recovery action types / stages ---------------------------------------
STAGE_ROLLBACK = 1
STAGE_RESCHEDULE = 2
STAGE_VOLUME_FIX = 3
STAGE_NODE_UPGRADE = 4
STAGE_MIGRATE = 5

STAGE_NAMES = {
    STAGE_ROLLBACK: "rollback-failed-kata-pods",
    STAGE_RESCHEDULE: "reschedule-misplaced-pods",
    STAGE_VOLUME_FIX: "fix-incompatible-volumes",
    STAGE_NODE_UPGRADE: "complete-partial-node-upgrades",
    STAGE_MIGRATE: "migrate-remaining-runc-pods",
}

ACTION_ROLLBACK_POD = "rollback_pod"
ACTION_RESCHEDULE_POD = "reschedule_pod"
ACTION_SCHEDULE_POD = "schedule_pod"
ACTION_FIX_VOLUME = "fix_volume"
ACTION_UPGRADE_NODE = "upgrade_node"
ACTION_EXCLUDE_NODE = "exclude_node"
ACTION_MIGRATE_POD = "migrate_pod"

# --- Node upgrade states ---------------------------------------------------
NODE_STATE_READY = "ready"
NODE_STATE_UPGRADING = "upgrading"
NODE_STATE_PARTIAL = "partial"
NODE_STATE_RUNC_ONLY = "runc_only"

NODE_UPGRADE_STATES = (
    NODE_STATE_READY,
    NODE_STATE_UPGRADING,
    NODE_STATE_PARTIAL,
    NODE_STATE_RUNC_ONLY,
)
