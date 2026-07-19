import { useCallback, useEffect, useState } from "react";
import { api, isApiError } from "../api";
import { useStore } from "../store";

// Operator recovery actions next to KILL: LAND (descend here) and RTH
// (return home, then land). Same two-click confirm pattern as KILL so a
// stray click can't redirect a flying drone. Mid-mission these ride the
// executor's abort/failsafe path; idle they command the backend directly.

function ConfirmButton({ label, confirmLabel, onFire }: {
  label: string; confirmLabel: string; onFire: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  useEffect(() => {
    if (!confirming) return;
    const t = window.setTimeout(() => setConfirming(false), 3000);
    return () => window.clearTimeout(t);
  }, [confirming]);
  return (
    <button
      className={`flight-btn ${confirming ? "flight-btn--confirm" : ""}`}
      onClick={confirming ? () => { setConfirming(false); onFire(); } : () => setConfirming(true)}
    >
      {confirming ? confirmLabel : label}
    </button>
  );
}

const TAKEOFF_ALT_M = 10;

export function FlightButtons() {
  const addMessage = useStore((s) => s.addMessage);

  const takeoff = useCallback(async () => {
    const res = await api.takeoff(TAKEOFF_ALT_M);
    addMessage({
      role: "system",
      text: isApiError(res)
        ? `TAKEOFF refused: ${res.error}`
        : `TAKEOFF commanded — climbing to ${TAKEOFF_ALT_M} m.`,
    });
  }, [addMessage]);

  const land = useCallback(async () => {
    const res = await api.land();
    addMessage({
      role: "system",
      text: isApiError(res) ? `LAND failed: ${res.error}` : "LAND commanded — descending here.",
    });
  }, [addMessage]);

  const rtl = useCallback(async () => {
    const res = await api.rtl();
    addMessage({
      role: "system",
      text: isApiError(res) ? `RTH failed: ${res.error}` : "RTH commanded — returning home.",
    });
  }, [addMessage]);

  return (
    <div className="glass flight-pill">
      <ConfirmButton label="TAKEOFF" confirmLabel="CONFIRM TAKEOFF" onFire={takeoff} />
      <ConfirmButton label="RTH" confirmLabel="CONFIRM RTH" onFire={rtl} />
      <ConfirmButton label="LAND" confirmLabel="CONFIRM LAND" onFire={land} />
    </div>
  );
}
