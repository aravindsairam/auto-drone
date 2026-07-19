import { useStore } from "../store";

// Bottom-right HUD: two SVG ring gauges (altitude, speed) + a compass, all
// driven by live telemetry. Ring fill is a fraction of a full sweep.
const RING_R = 24;
const RING_C = 2 * Math.PI * RING_R; // ~150.8
const SPD_MAX_M_S = 15; // full-scale for the speed ring (typical multirotor)
const ALT_MAX_FALLBACK_M = 30; // until /api/config lands

const clamp01 = (x: number) => Math.max(0, Math.min(1, x));

function Ring({ frac, stroke, value, label }: {
  frac: number; stroke: string; value: string; label: string;
}) {
  return (
    <div className="glass gauge">
      <div className="gauge__ring">
        <svg width="56" height="56" viewBox="0 0 56 56">
          <circle cx="28" cy="28" r={RING_R} fill="none" stroke="rgba(255,255,255,0.1)" strokeWidth="4" />
          <circle
            cx="28" cy="28" r={RING_R} fill="none" stroke={stroke} strokeWidth="4"
            strokeLinecap="round"
            strokeDasharray={`${clamp01(frac) * RING_C} ${RING_C}`}
            transform="rotate(-90 28 28)"
          />
        </svg>
        <span className="gauge__value">{value}</span>
      </div>
      <span className="gauge__label">{label}</span>
    </div>
  );
}

export function HudGauges() {
  const t = useStore((s) => s.telemetry);
  const config = useStore((s) => s.config);

  const alt = t?.alt_m ?? 0;
  const spd = t?.speed_m_s ?? 0;
  const hdg = ((t?.heading_deg ?? 0) % 360 + 360) % 360;
  const altMax = config?.geofence.max_altitude_m ?? ALT_MAX_FALLBACK_M;
  const hdgLabel = String(Math.round(hdg) % 360).padStart(3, "0");

  return (
    <div className="hud">
      <Ring frac={alt / altMax} stroke="#e6edf3" value={alt.toFixed(1)} label="ALT m" />
      <Ring frac={spd / SPD_MAX_M_S} stroke="#d1d5db" value={spd.toFixed(1)} label="SPD m/s" />
      <div className="glass gauge">
        <div className="compass">
          <span className="compass__n">N</span>
          <div className="compass__needle" style={{ transform: `rotate(${hdg}deg)` }}>
            <div className="compass__arrow" />
          </div>
          <span className="compass__value">{hdgLabel}</span>
        </div>
        <span className="gauge__label">HDG</span>
      </div>
    </div>
  );
}
