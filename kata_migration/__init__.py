"""Offline validator for runc -> Kata RuntimeClass migration.

The package analyses a static JSON snapshot of a Kubernetes cluster and
computes, per pod:

* the nodes that can run the target RuntimeClass (feature, handler and
  scheduling-constraint gates plus volume compatibility);
* the migration phase (healthy / erroneous schedule / rollback / blocked /
  waiting for node upgrade / ready to migrate);
* erroneous schedules, blocked pods, rollback candidates and an ordered
  recovery plan.

It never connects to Kubernetes or invokes ``kubectl``.
"""

from .models import (
    EventRecord,
    EventSignature,
    MigrationScenario,
    Node,
    PodTemplate,
    PodVolume,
    RuntimeClassSpec,
    ScenarioError,
    SchedulingRecord,
    Toleration,
    Taint,
    ValidationOptions,
    VolumeSpec,
)
from .report import MigrationReport, render_text
from .scenario import build_scenario, load_scenario, load_scenario_file
from .validator import MigrationValidator, validate_scenario

__version__ = "1.0.0"

__all__ = [
    "EventRecord",
    "EventSignature",
    "MigrationScenario",
    "MigrationReport",
    "MigrationValidator",
    "Node",
    "PodTemplate",
    "PodVolume",
    "RuntimeClassSpec",
    "ScenarioError",
    "SchedulingRecord",
    "Toleration",
    "Taint",
    "ValidationOptions",
    "VolumeSpec",
    "build_scenario",
    "load_scenario",
    "load_scenario_file",
    "render_text",
    "validate_scenario",
]
