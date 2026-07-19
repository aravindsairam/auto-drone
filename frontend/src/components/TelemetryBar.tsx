import { useEffect, useRef, useState, type ReactNode } from "react";
import { useStore } from "../store";

// Great-circle-ish planar distance (same approximation the store uses for the
// flown path) — good enough at drone-flight scales.
function distanceM(a: [number, number], b: [number, number]): number {
  const dLat = (b[0] - a[0]) * 111_320;
  const dLon = (b[1] - a[1]) * 111_320 * Math.cos((a[0] * Math.PI) / 180);
  return Math.hypot(dLat, dLon);
}

// Battery bar fill follows the same thresholds as the design tokens.
function battColor(pct: number): string {
  if (pct <= 20) return "#e7563e";
  if (pct <= 40) return "#e3b341";
  return "#d1d5db";
}

function Seg({ label, children, warn, bad }: {
  label: ReactNode; children: ReactNode; warn?: boolean; bad?: boolean;
}) {
  const cls = warn ? "telemetry__value--warn" : bad ? "telemetry__value--bad" : "";
  return (
    <div className="telemetry__seg">
      <span className="telemetry__label">{label}</span>
      <span className={`telemetry__value ${cls}`}>{children}</span>
    </div>
  );
}

export function TelemetryBar() {
  const t = useStore((s) => s.telemetry);

  // Vertical speed isn't in the wire telemetry; derive climb rate from the
  // altitude/timestamp stream (EMA-smoothed against 5 Hz jitter). Presentation
  // only — no store state added.
  const prev = useRef<{ alt: number; ts: number } | null>(null);
  const [vs, setVs] = useState(0);
  useEffect(() => {
    if (!t) {
      prev.current = null;
      return;
    }
    const p = prev.current;
    prev.current = { alt: t.alt_m, ts: t.timestamp };
    if (!p) return;
    const dt = t.timestamp - p.ts;
    if (dt <= 0.02 || dt > 5) return; // ignore gaps / reconnect jumps
    const raw = (t.alt_m - p.alt) / dt;
    setVs((v) => 0.6 * v + 0.4 * raw);
  }, [t]);

  if (!t) {
    return (
      <div className="glass telemetry">
        <Seg label="STATUS">waiting for telemetry&hellip;</Seg>
      </div>
    );
  }

  const home: [number, number] = [t.home_lat ?? t.lat, t.home_lon ?? t.lon];
  const distHome = distanceM([t.lat, t.lon], home);
  const battW = `${Math.max(0, Math.min(100, t.battery_pct))}%`;

  return (
    <div className="glass telemetry">
      <Seg label="MODE" warn={t.armed}>
        {t.mode}
        {t.armed ? "·ARMED" : ""}
      </Seg>
      <Seg label="ALT">{t.alt_m.toFixed(1)} m</Seg>
      <Seg label="VS">
        {vs >= 0 ? "+" : ""}
        {vs.toFixed(1)} m/s
      </Seg>
      <Seg label="SPD">{t.speed_m_s.toFixed(1)} m/s</Seg>
      <Seg label="DIST HOME">{distHome.toFixed(0)} m</Seg>
      <Seg label="HDG">{t.heading_deg.toFixed(0)}&deg;</Seg>
      <div className="telemetry__seg">
        <span className="telemetry__label">BATT {t.battery_pct.toFixed(0)}%</span>
        <span className="batt">
          <span className="batt__fill" style={{ width: battW, background: battColor(t.battery_pct) }} />
        </span>
      </div>
      <Seg label="GPS" bad={!t.gps_ok}>{t.gps_ok ? "OK" : "NO FIX"}</Seg>
      <Seg label="EKF" bad={!t.ekf_ok}>{t.ekf_ok ? "OK" : "BAD"}</Seg>
    </div>
  );
}
