#!/usr/bin/env bash
# Build auto_drone's standalone ROS2 message workspace (px4_msgs).
# Run once; afterwards fly.sh sources ros2_ws/install automatically.
# NOTE: no `set -u` -- ROS2 setup.bash references unbound vars and would abort.
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROS_DISTRO_SETUP="${ROS_DISTRO_SETUP:-/opt/ros/humble/setup.bash}"

if [ ! -f "$ROS_DISTRO_SETUP" ]; then
  echo "ROS setup not found at $ROS_DISTRO_SETUP (set ROS_DISTRO_SETUP=...)." >&2
  exit 1
fi

# shellcheck disable=SC1090
source "$ROS_DISTRO_SETUP"
cd "$ROOT/ros2_ws"
echo "[build_ros2] colcon build px4_msgs (this takes a few minutes the first time)..."
colcon build --packages-select px4_msgs
echo
echo "[build_ros2] done. px4_msgs is now standalone in ros2_ws/install."
echo "             fly with:  scripts/fly.sh --backend ros2 \"take off to 5 meters\""
