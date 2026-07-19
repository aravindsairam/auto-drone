"""ROS2 / PX4 offboard backend (micro-XRCE-DDS, px4_msgs).

Matched to the proven Vimanix ros2_bridge against PX4 SITL (gz_x500) + px4_msgs
2.0.1. The streamed setpoint is px4_msgs ``GotoSetpoint`` -- it carries max
horizontal/vertical speed and max heading rate, so the Safety Kernel's caps map
directly onto Auterion ``GotoControlLimits`` at the firmware boundary.

Critical PX4 details (do not "simplify" these -- they are why it flies):
  * Versioned out-topics: vehicle_local_position_v1, vehicle_status_v3,
    battery_status_v1 (vehicle_global_position is unversioned).
  * QoS: BEST_EFFORT, KEEP_LAST, depth=1.
  * Engage order: stream OffboardControlMode+GotoSetpoint for ~2 s, THEN arm
    (VEHICLE_CMD_COMPONENT_ARM_DISARM p1=1), wait 0.5 s, THEN OFFBOARD
    (VEHICLE_CMD_DO_SET_MODE p1=1 p2=6). A valid setpoint must already stream.

rclpy + px4_msgs come from a sourced ROS2 + PX4 workspace (not pip); this module
is imported only when you select the ros2 backend.

Bring-up smoke test:  python -m autodrone.backends.ros2_backend
"""

from __future__ import annotations

import asyncio
import math
import threading

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSHistoryPolicy, QoSProfile, QoSReliabilityPolicy

from px4_msgs.msg import (
    BatteryStatus,
    GotoSetpoint,
    OffboardControlMode,
    VehicleCommand,
    VehicleGlobalPosition,
    VehicleLocalPosition,
    VehicleStatus,
)

from autodrone.models import DroneState, Waypoint

_EARTH_R = 6_371_000.0
_NAV_STATE_NAMES = {0: "MANUAL", 1: "ALTCTL", 2: "POSCTL", 4: "HOLD", 14: "OFFBOARD",
                    17: "RTL", 18: "LAND"}


def _px4_qos() -> QoSProfile:
    # Must match PX4's micro-XRCE-DDS pub QoS or subscriptions silently get nothing.
    return QoSProfile(
        reliability=QoSReliabilityPolicy.BEST_EFFORT,
        history=QoSHistoryPolicy.KEEP_LAST,
        depth=1,
    )


class _PX4Node(Node):
    """rclpy node: caches telemetry and streams the current setpoint at 10 Hz."""

    def __init__(self, ns_in: str = "/fmu/in", ns_out: str = "/fmu/out",
                 stream_hz: float = 10.0) -> None:
        super().__init__("autodrone_px4_backend")
        qos = _px4_qos()
        self.local = VehicleLocalPosition()
        self.glob = VehicleGlobalPosition()
        self.status = VehicleStatus()
        self.battery = BatteryStatus()
        self._have_local = False

        self.create_subscription(VehicleLocalPosition, f"{ns_out}/vehicle_local_position_v1",
                                 self._on_local, qos)
        self.create_subscription(VehicleGlobalPosition, f"{ns_out}/vehicle_global_position",
                                 self._on_global, qos)
        self.create_subscription(VehicleStatus, f"{ns_out}/vehicle_status_v3",
                                 self._on_status, qos)
        self.create_subscription(BatteryStatus, f"{ns_out}/battery_status_v1",
                                 self._on_battery, qos)

        self._pub_ocm = self.create_publisher(OffboardControlMode, f"{ns_in}/offboard_control_mode", qos)
        self._pub_goto = self.create_publisher(GotoSetpoint, f"{ns_in}/goto_setpoint", qos)
        self._pub_cmd = self.create_publisher(VehicleCommand, f"{ns_in}/vehicle_command", qos)

        self._target: Waypoint | None = None
        self._caps = (3.0, 1.5, 30.0)  # h m/s, v m/s, yaw deg/s
        self._streaming = False
        self.create_timer(1.0 / stream_hz, self._stream)

    # -- subscriptions -----------------------------------------------------

    def _on_local(self, msg):
        self.local = msg
        self._have_local = True

    def _on_global(self, msg):
        self.glob = msg

    def _on_status(self, msg):
        self.status = msg

    def _on_battery(self, msg):
        self.battery = msg

    # -- streaming ---------------------------------------------------------

    def set_target(self, wp: Waypoint, h: float, v: float, yaw_rate_deg_s: float) -> None:
        self._target = wp
        self._caps = (h, v, yaw_rate_deg_s)

    def set_streaming(self, on: bool) -> None:
        self._streaming = on

    def _now_us(self) -> int:
        return int(self.get_clock().now().nanoseconds / 1000)

    def _stream(self) -> None:
        if not self._streaming:
            return
        ts = self._now_us()
        ocm = OffboardControlMode()
        ocm.timestamp = ts
        ocm.position = True
        self._pub_ocm.publish(ocm)

        if self._target is None or not self._have_local:
            return
        north, east = self._to_ned(self._target.lat, self._target.lon)
        h, v, yaw_rate = self._caps
        sp = GotoSetpoint()
        sp.timestamp = ts
        sp.position = [float(north), float(east), float(-self._target.alt_m)]  # NED
        if self._target.heading_deg is not None:
            sp.flag_control_heading = True
            sp.heading = math.radians(self._target.heading_deg)
        sp.flag_set_max_horizontal_speed = True
        sp.max_horizontal_speed = float(h)
        sp.flag_set_max_vertical_speed = True
        sp.max_vertical_speed = float(v)
        sp.flag_set_max_heading_rate = True
        sp.max_heading_rate = float(math.radians(yaw_rate))
        self._pub_goto.publish(sp)

    def _to_ned(self, lat: float, lon: float) -> tuple[float, float]:
        """Equirectangular projection to local NED off the EKF reference origin
        (matches the Vimanix bridge)."""
        ref_lat = self.local.ref_lat
        ref_lon = self.local.ref_lon
        north = math.radians(lat - ref_lat) * _EARTH_R
        east = math.radians(lon - ref_lon) * _EARTH_R * math.cos(math.radians(ref_lat))
        return north, east

    def send_command(self, command: int, param1: float = 0.0, param2: float = 0.0) -> None:
        cmd = VehicleCommand()
        cmd.timestamp = self._now_us()
        cmd.command = command
        cmd.param1 = param1
        cmd.param2 = param2
        cmd.target_system = 1
        cmd.target_component = 1
        cmd.source_system = 1
        cmd.source_component = 1
        cmd.from_external = True
        self._pub_cmd.publish(cmd)


class ROS2Backend:
    """DroneBackend over PX4. Spins rclpy in a daemon thread; async methods set
    the streamed target or send VehicleCommands. ALL gating is in the executor."""

    def __init__(self, ns_in: str = "/fmu/in", ns_out: str = "/fmu/out") -> None:
        self._ns_in, self._ns_out = ns_in, ns_out
        self._node: _PX4Node | None = None
        self._spin_thread: threading.Thread | None = None

    async def connect(self) -> None:
        if not rclpy.ok():
            rclpy.init()
        self._node = _PX4Node(self._ns_in, self._ns_out)
        self._spin_thread = threading.Thread(target=rclpy.spin, args=(self._node,), daemon=True)
        self._spin_thread.start()
        for _ in range(100):  # wait up to 10 s for first local position
            if self._node._have_local:
                return
            await asyncio.sleep(0.1)
        raise RuntimeError(
            "no telemetry on /fmu/out/vehicle_local_position_v1 -- is the XRCE agent "
            "and PX4 SITL running, and is px4_msgs the same version?")

    async def get_state(self) -> DroneState:
        n = self._node
        nav = _NAV_STATE_NAMES.get(int(n.status.nav_state), f"NAV_{n.status.nav_state}")
        armed = int(n.status.arming_state) == 2  # ARMING_STATE_ARMED
        speed = math.hypot(n.local.vx, n.local.vy)
        remaining = n.battery.remaining
        return DroneState(
            lat=n.glob.lat, lon=n.glob.lon, alt_m=-n.local.z,
            heading_deg=math.degrees(n.local.heading), speed_m_s=speed,
            armed=armed, mode=nav,
            battery_pct=remaining * 100.0 if remaining and remaining >= 0 else 100.0,
            gps_ok=bool(n.local.xy_valid and n.local.z_valid),
            ekf_ok=bool(n.local.xy_valid),
            home_lat=n.local.ref_lat if n.local.xy_global else None,
            home_lon=n.local.ref_lon if n.local.xy_global else None,
            home_set=bool(n.local.xy_global),
        )

    async def arm(self) -> None:  # ABC compliance; executor engages via start_offboard
        self._node.send_command(VehicleCommand.VEHICLE_CMD_COMPONENT_ARM_DISARM, param1=1.0)

    async def disarm(self) -> None:
        self._node.send_command(VehicleCommand.VEHICLE_CMD_COMPONENT_ARM_DISARM, param1=0.0)

    async def start_offboard(self) -> None:
        """Engage: stream the (already-set) setpoint ~2 s, arm, then OFFBOARD.
        The executor calls set_target() with the first waypoint before this."""
        self._node.set_streaming(True)
        await asyncio.sleep(2.0)  # PX4 needs a setpoint stream established first
        self._node.send_command(VehicleCommand.VEHICLE_CMD_COMPONENT_ARM_DISARM, param1=1.0)
        await asyncio.sleep(0.5)
        self._node.send_command(VehicleCommand.VEHICLE_CMD_DO_SET_MODE, param1=1.0, param2=6.0)
        await asyncio.sleep(0.5)

    async def stop_offboard(self) -> None:
        self._node.set_streaming(False)

    async def set_target(self, wp, max_h_speed, max_v_speed, max_yaw_rate_deg_s) -> None:
        self._node.set_target(wp, max_h_speed, max_v_speed, max_yaw_rate_deg_s)

    async def land(self) -> None:
        self._node.set_streaming(False)
        self._node.send_command(VehicleCommand.VEHICLE_CMD_NAV_LAND)
        await self._wait_disarmed()

    async def rtl(self) -> None:
        self._node.set_streaming(False)
        self._node.send_command(VehicleCommand.VEHICLE_CMD_NAV_RETURN_TO_LAUNCH)
        await self._wait_disarmed()

    async def hold(self) -> None:
        # Hold at current position by streaming it as the setpoint.
        st = await self.get_state()
        self._node.set_target(Waypoint(st.lat, st.lon, st.alt_m, st.heading_deg),
                              *self._node._caps)
        self._node.set_streaming(True)

    async def emergency_stop(self, action: str) -> None:
        if action == "land":
            await self.land()
        else:
            await self.hold()

    async def _wait_disarmed(self, timeout_s: float = 90.0) -> None:
        for _ in range(int(timeout_s * 5)):
            if not (await self.get_state()).armed:
                return
            await asyncio.sleep(0.2)


def main() -> None:  # bring-up smoke test
    async def run():
        be = ROS2Backend()
        await be.connect()
        st = await be.get_state()
        print(f"connected: mode={st.mode} armed={st.armed} alt={st.alt_m:.1f} "
              f"lat={st.lat:.6f} lon={st.lon:.6f} batt={st.battery_pct:.0f}%")
    asyncio.run(run())


if __name__ == "__main__":
    main()
