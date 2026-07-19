#!/usr/bin/env bash
# Source ROS2 + px4_msgs + the venv, then run autodrone on the ros2 backend.
#
#   scripts/fly.sh                                   # interactive chat
#   scripts/fly.sh "take off to 5 meters, then land" # one-shot
#   scripts/fly.sh --model gemma4:e4b "fly a 12 m circle"
#
# px4_msgs resolution order:
#   1. auto_drone's own ros2_ws/install   (run scripts/build_ros2.sh once)
#   2. the existing Vimanix ros2_bridge build (fallback, zero rebuild)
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
  echo "[fly] using Vimanix's px4_msgs build (run scripts/build_ros2.sh for a standalone one)"
  # shellcheck disable=SC1090
  source "$VIMANIX_INSTALL"
else
  echo "px4_msgs not found. Build it first:  scripts/build_ros2.sh" >&2
  exit 1
fi

# Sanity: can the venv python import px4_msgs + rclpy via the sourced PYTHONPATH?
if ! "$ROOT/venv/bin/python" -c "import rclpy, px4_msgs.msg" 2>/dev/null; then
  echo "[fly] ERROR: venv python cannot import rclpy/px4_msgs." >&2
  echo "      Likely a Python-version mismatch (venv must match ROS Humble's 3.10)." >&2
  echo "      Check: $ROOT/venv/bin/python --version   vs   /opt/ros/humble (python3.10)" >&2
  exit 1
fi

exec "$ROOT/venv/bin/autodrone" --backend ros2 "$@"
