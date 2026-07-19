"""Drone backends. The pure core + executor target the DroneBackend ABC; pick a
concrete backend at the edge (SimBackend for tests/offline, ROS2Backend for PX4)."""

from autodrone.backends.base import DroneBackend
from autodrone.backends.sim_backend import SimBackend

__all__ = ["DroneBackend", "SimBackend"]
