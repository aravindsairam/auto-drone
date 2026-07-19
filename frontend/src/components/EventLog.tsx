import { useEffect, useRef } from "react";
import { useStore } from "../store";
import type { MissionEvent } from "../types";

function fmtTime(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString([], { hour12: false });
}

// Level maps to the log-row color ramp: info = dim, success = bright,
// warn = amber (failsafes stay amber — red is reserved for KILL/ABORT).
function describe(e: MissionEvent): { text: string; level: string } {
  switch (e.event) {
    case "plan_start":
      return { text: `mission ${e.plan_id ?? ""} started`, level: "info" };
    case "step_start":
      return { text: `step ${(e.index ?? 0) + 1}: ${e.action}…`, level: "info" };
    case "step_done":
      return {
        text: `step ${(e.index ?? 0) + 1} done` +
          (e.alt_m !== undefined ? ` · alt ${e.alt_m.toFixed(1)} m` : ""),
        level: "success",
      };
    case "plan_done":
      return { text: "mission completed", level: "success" };
    case "abort":
      return { text: `ABORT: ${e.reason} → ${e.failsafe}`, level: "warn" };
    case "preflight_failed":
      return { text: `preflight failed: ${(e.reasons ?? []).join(", ")}`, level: "warn" };
    default:
      return { text: e.event, level: "info" };
  }
}

// Bottom ticker (latest event, always visible) + an expandable popover with the
// full history. Left offset / max-width slide with the mission drawer.
export function EventLog({ chatOpen, logOpen, onToggleLog }: {
  chatOpen: boolean; logOpen: boolean; onToggleLog: () => void;
}) {
  const events = useStore((s) => s.events);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight });
  }, [events, logOpen]);

  const latest = events[events.length - 1];
  const left = chatOpen ? "372px" : "16px";
  const maxWidth = chatOpen ? "calc(100vw - 714px)" : "calc(100vw - 358px)";

  return (
    <>
      {logOpen && (
        <div className="log-popover" style={{ left, maxWidth }}>
          <div className="log-popover__header">EVENTS</div>
          <div className="log-popover__list" ref={scrollRef}>
            {events.length === 0 && (
              <div className="log-row log-row--muted">no mission events yet</div>
            )}
            {events.map((e, i) => {
              const { text, level } = describe(e);
              return (
                <div key={i} className={`log-row log-row--${level}`}>
                  <span className="log-row__time">{fmtTime(e.ts)}</span>
                  {text}
                </div>
              );
            })}
          </div>
        </div>
      )}

      <div className="ticker" style={{ left, maxWidth }}>
        {latest ? (
          <>
            <span className="ticker__time">{fmtTime(latest.ts)}</span>
            <span className="ticker__msg">{describe(latest).text}</span>
          </>
        ) : (
          <span className="ticker__msg">no mission events yet</span>
        )}
        <button className="ticker__toggle" onClick={onToggleLog}>
          {logOpen ? "▾ log" : "▴ log"}
        </button>
      </div>
    </>
  );
}
