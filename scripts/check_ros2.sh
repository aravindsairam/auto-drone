#!/usr/bin/env bash
# Connection-only smoke test: sources ROS2 + px4_msgs + venv, connects to PX4,
# prints one telemetry snapshot, exits. No LLM/Ollama involved -- use this to
# confirm the ROS2 link before trying to fly.
# NOTE: no `set -u` -- ROS2 setup.bash references unbound vars and would abort.
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROS_DISTRO_SETUP="${ROS_DISTRO_SETUP:-/opt/ros/humble/setup.bash}"
VIMANIX_INSTALL="/home/sai/PROJECT_ADT/Tech/Vimanix/ros2_bridge/install/setup.bash"

# shellcheck disable=SC1090
source "$ROS_DISTRO_SETUP"
if [ -f "$ROOT/ros2_ws/install/setup.bash" ]; then
  # shellcheck disable=SC1090
  source "$ROOT/ros2_ws/install/setup.bash"
elif [ -f "$VIMANIX_INSTALL" ]; then
  # shellcheck disable=SC1090
  source "$VIMANIX_INSTALL"
else
  echo "px4_msgs not found. Build it:  scripts/build_ros2.sh" >&2; exit 1
fi

echo "[check] connecting to PX4 (needs SITL + XRCE agent running)..."
exec "$ROOT/venv/bin/python" -m autodrone.backends.ros2_backend
