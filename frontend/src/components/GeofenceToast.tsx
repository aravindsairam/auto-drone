import { useStore } from "../store";

// Amber proximity warning: appears while armed and closing on the geofence
// boundary. Distance is derived live from telemetry + the configured fence
// radius (no new store state). Left offset tracks the mission drawer.
const WARN_BAND_M = 15; // start warning this far from the boundary

function distanceM(a: [number, number], b: [number, number]): number {
  const dLat = (b[0] - a[0]) * 111_320;
  const dLon = (b[1] - a[1]) * 111_320 * Math.cos((a[0] * Math.PI) / 180);
  return Math.hypot(dLat, dLon);
}

export function GeofenceToast({ chatOpen }: { chatOpen: boolean }) {
  const t = useStore((s) => s.telemetry);
  const config = useStore((s) => s.config);

  if (!t || !config || !t.armed) return null;

  const home: [number, number] = [t.home_lat ?? t.lat, t.home_lon ?? t.lon];
  const toBoundary = config.geofence.max_radius_from_home_m - distanceM([t.lat, t.lon], home);
  if (toBoundary > WARN_BAND_M) return null;

  const msg = toBoundary >= 0
    ? `${toBoundary.toFixed(0)} m to boundary`
    : `${(-toBoundary).toFixed(0)} m past boundary`;

  return (
    <div className="toast" style={{ left: chatOpen ? "372px" : "160px" }}>
      <span className="toast__tag">&#9650; GEOFENCE</span>
      <span className="toast__msg">{msg}</span>
    </div>
  );
}
