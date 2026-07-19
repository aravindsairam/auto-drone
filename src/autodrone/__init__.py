"""autodrone -- text-to-autonomous-drone navigation.

Natural language -> validated MissionPlan -> gated PX4 execution.

Layers (low coupling, each independently testable):
  geo          pure spherical geometry
  models       shared dataclasses (Waypoint, DroneState, MissionPlan, ...)
  patterns/    pure pattern generators (geometric outlines, coverage paths)
  safety/      the Safety Kernel (limits, geofence, killswitch, gates)
  planner/     LLM text -> MissionPlan + validation
  backends/    DroneBackend ABC + ROS2/PX4 implementation
  executor     runs an approved plan step-by-step under the kernel's gates
"""

__version__ = "0.1.0"
