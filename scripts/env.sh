# SOURCE this file (do not execute it):   source scripts/env.sh
#
# Sets up the current shell to fly: ROS2 Humble + px4_msgs + the autodrone venv.
# After sourcing, just run:   autodrone --backend ros2 "take off to 5 meters, then land"
#
# Assumes you've already started (in their own terminals): ollama serve,
# PX4 SITL (gz_x500), MicroXRCEAgent, QGroundControl.

_ad_root="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"

# 1. ROS2 (harmless if you already sourced it).
source /opt/ros/humble/setup.bash

# 2. px4_msgs -- prefer auto_drone's own ros2_ws, fall back to the Vimanix build.
if [ -f "$_ad_root/ros2_ws/install/setup.bash" ]; then
  source "$_ad_root/ros2_ws/install/setup.bash"
  echo "[env] px4_msgs: auto_drone/ros2_ws"
elif [ -f "/home/sai/PROJECT_ADT/Tech/Vimanix/ros2_bridge/install/setup.bash" ]; then
  source "/home/sai/PROJECT_ADT/Tech/Vimanix/ros2_bridge/install/setup.bash"
  echo "[env] px4_msgs: Vimanix build (run scripts/build_ros2.sh to make ros2_ws standalone)"
else
  echo "[env] WARNING: px4_msgs not built -- run: scripts/build_ros2.sh"
fi

# 3. Python venv (provides autodrone + pyyaml + numpy + ollama client).
source "$_ad_root/venv/bin/activate"
# Make sure the 'autodrone' console command exists.
if ! command -v autodrone >/dev/null 2>&1; then
  pip install -e "$_ad_root" >/dev/null 2>&1
fi

echo "[env] ready: $(python --version 2>&1), venv $(basename "$VIRTUAL_ENV")"
echo "[env] fly:   autodrone --backend ros2 \"take off to 5 meters, then land\""
echo "[env] chat:  autodrone --backend ros2"
