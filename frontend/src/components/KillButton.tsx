import { useCallback, useEffect, useState } from "react";
import { api, isApiError } from "../api";
import { useStore } from "../store";

// Two-click kill: first click arms the confirm state for 3 s, second click
// trips the software kill-switch (backend commands the killswitch_action
// failsafe immediately, mission running or not).
export function KillButton() {
  const killTripped = useStore((s) => s.killTripped);
  const setKillTripped = useStore((s) => s.setKillTripped);
  const addMessage = useStore((s) => s.addMessage);
  const config = useStore((s) => s.config);
  const [confirming, setConfirming] = useState(false);

  useEffect(() => {
    if (!confirming) return;
    const t = window.setTimeout(() => setConfirming(false), 3000);
    return () => window.clearTimeout(t);
  }, [confirming]);

  const kill = useCallback(async () => {
    setConfirming(false);
    const res = await api.kill();
    if (isApiError(res)) {
      addMessage({ role: "system", text: `KILL FAILED: ${res.error}` });
      return;
    }
    setKillTripped(true);
    addMessage({ role: "system", text: `KILL: switch tripped — ${res.action}` });
  }, [addMessage, setKillTripped]);

  const reset = useCallback(async () => {
    const res = await api.killReset();
    if (isApiError(res)) {
      addMessage({ role: "system", text: `Kill reset refused: ${res.error}` });
      return;
    }
    setKillTripped(false);
    addMessage({ role: "system", text: "Kill-switch reset and re-armed." });
  }, [addMessage, setKillTripped]);

  if (killTripped) {
    return (
      <div className="kill-tripped">
        <span className="kill-tripped__label">KILLED ({config?.killswitch_action ?? "?"})</span>
        <button className="btn btn--ghost btn--sm" onClick={reset}>RESET</button>
      </div>
    );
  }

  return (
    <button
      className={`kill-btn ${confirming ? "kill-btn--confirm" : ""}`}
      onClick={confirming ? kill : () => setConfirming(true)}
    >
      {confirming ? "CONFIRM KILL" : "KILL"}
    </button>
  );
}
