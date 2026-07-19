import { useCallback, useEffect, useRef, useState } from "react";
import { api, isApiError } from "../api";
import { useStore } from "../store";
import type { ChatMessage, Plan, StepStatus } from "../types";

function StepIcon({ status, index }: { status: StepStatus; index: number }) {
  switch (status) {
    case "completed":
      return <span className="step-icon step-icon--done">&#x2713;</span>;
    case "executing":
      return <span className="step-icon step-icon--executing">&#x25CF;</span>;
    case "failed":
    case "aborted":
      return <span className="step-icon step-icon--failed">&#x2715;</span>;
    default:
      return <span className="step-icon step-icon--pending">{index + 1}</span>;
  }
}

function titleize(action: string): string {
  return action.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

function fmtParams(params: Record<string, unknown>): string {
  const parts = Object.entries(params)
    .filter(([, v]) => v !== null && v !== undefined)
    // arrays (field polygons etc.) are summarized, never dumped inline
    .map(([k, v]) => (Array.isArray(v) ? `${k}=[${v.length} pts]` : `${k}=${v}`));
  return parts.join(" · ");
}

function PlanCard({ plan, live }: { plan: Plan; live: boolean }) {
  const stepStatus = useStore((s) => s.stepStatus);
  const showPlanned = useStore((s) => s.showPlanned);
  const setShowPlanned = useStore((s) => s.setShowPlanned);

  const statusOf = (i: number): StepStatus =>
    live ? (stepStatus[i] ?? "pending") : plan.steps[i].status;
  const total = plan.steps.length;
  const doneCount = plan.steps.filter((_, i) => statusOf(i) === "completed").length;
  const executingIdx = plan.steps.findIndex((_, i) => statusOf(i) === "executing");
  const currentStep = executingIdx >= 0 ? executingIdx + 1 : Math.min(doneCount + 1, total);
  const pct = total ? Math.round((doneCount / total) * 100) : 0;
  const s = plan.summary;

  return (
    <div className={`plan-card ${live ? "" : "plan-card--stale"}`}>
      <div className="plan-card__header">
        <span className="plan-card__id">PLAN {plan.plan_id}</span>
        <span className="plan-card__step-of">step {currentStep} of {total}</span>
      </div>

      <div className="plan-card__progress">
        <span className="plan-card__progress-fill" style={{ width: `${pct}%` }} />
      </div>

      <div className="plan-steps">
        {plan.steps.map((step, i) => {
          const st = statusOf(i);
          const detail = step.description || fmtParams(step.params);
          return (
            <div key={step.id} className={`plan-step plan-step--${st}`}>
              <StepIcon status={st} index={i} />
              <div className="plan-step__body">
                <div className="plan-step__title">{titleize(step.action)}</div>
                {detail && <div className="plan-step__detail">{detail}</div>}
              </div>
            </div>
          );
        })}
      </div>

      <div className="plan-card__footer">
        {s.waypoints} wp
        {s.max_dist_m !== undefined && <> &middot; max {s.max_dist_m.toFixed(0)} m out</>}
        {s.alt_min_m !== undefined && <> &middot; alt {s.alt_min_m.toFixed(0)}&ndash;{s.alt_max_m?.toFixed(0)} m</>}
      </div>

      {live && (
        <button className="plan-card__toggle" onClick={() => setShowPlanned(!showPlanned)}>
          {showPlanned ? "hide on map" : "show on map"}
        </button>
      )}
    </div>
  );
}

export function ChatPanel({ onCollapse }: { onCollapse: () => void }) {
  const messages = useStore((s) => s.messages);
  const plan = useStore((s) => s.plan);
  const missionState = useStore((s) => s.missionState);
  const addMessage = useStore((s) => s.addMessage);
  const setPlan = useStore((s) => s.setPlan);
  const setMissionState = useStore((s) => s.setMissionState);
  const setShowPlanned = useStore((s) => s.setShowPlanned);
  const resetMission = useStore((s) => s.resetMission);

  const [input, setInput] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight });
  }, [messages, missionState]);

  const send = useCallback(async () => {
    const prompt = input.trim();
    if (!prompt || missionState === "planning") return;
    setInput("");
    addMessage({ role: "user", text: prompt });
    setMissionState("planning");

    const res = await api.plan(prompt);
    if (isApiError(res) || !res.ok) {
      // Failure bodies carry either `errors` (planner/validation, HTTP 200) or
      // `error` (transport/HTTP). isApiError is true for both, so read both.
      const r = res as { error?: string; errors?: string[] };
      const detail = r.errors?.join("; ") ?? r.error ?? "planning failed";
      addMessage({ role: "assistant", text: `Planning failed: ${detail}` });
      setMissionState("idle");
      return;
    }
    setPlan(res.plan);
    setShowPlanned(true);
    addMessage({
      role: "assistant",
      text: res.can_execute
        ? "Here's the plan — previewing on the map."
        : "Plan ready, but a mission is still executing.",
      plan: res.plan,
    });
    setMissionState("planned");
  }, [input, missionState, addMessage, setPlan, setMissionState, setShowPlanned]);

  const confirmExecute = useCallback(async () => {
    if (!plan) return;
    setMissionState("executing");
    const res = await api.execute(plan.plan_id);
    if (isApiError(res)) {
      addMessage({ role: "system", text: `Execution refused: ${res.error}` });
      setMissionState("planned");
    }
  }, [plan, addMessage, setMissionState]);

  const reject = useCallback(async () => {
    if (plan) await api.reject(plan.plan_id);
    addMessage({ role: "system", text: "Plan rejected." });
    resetMission();
  }, [plan, addMessage, resetMission]);

  const abort = useCallback(async () => {
    const res = await api.abort();
    if (isApiError(res)) addMessage({ role: "system", text: `Abort failed: ${res.error}` });
  }, [addMessage]);

  const renderMsg = (msg: ChatMessage, i: number) => (
    <div key={i} className={`msg msg--${msg.role}`}>
      {msg.text && <div className={`bubble bubble--${msg.role}`}>{msg.text}</div>}
      {msg.plan && <PlanCard plan={msg.plan} live={msg.plan.plan_id === plan?.plan_id} />}
    </div>
  );

  const inputDisabled = missionState === "planning" || missionState === "confirming"
    || missionState === "executing";

  return (
    <div className="drawer">
      <div className="drawer__header">
        <span className="drawer__title">MISSION</span>
        <button className="drawer__collapse" title="Collapse panel" onClick={onCollapse}>
          &#x276E;
        </button>
      </div>

      <div className="drawer__messages" ref={scrollRef}>
        {messages.map(renderMsg)}
        {missionState === "planning" && (
          <div className="msg msg--assistant">
            <div className="bubble bubble--assistant bubble--loading">Planning&hellip;</div>
          </div>
        )}
      </div>

      <div className="drawer__footer">
        {missionState === "planned" && (
          <div className="drawer__actions">
            <button className="btn btn--ghost" onClick={reject}>REJECT</button>
            <button className="btn btn--primary" onClick={() => setMissionState("confirming")}>
              EXECUTE
            </button>
          </div>
        )}

        {missionState === "confirming" && plan && (
          <div className="approval">
            <div className="approval__warning">&#9650; APPROVE AND FLY?</div>
            <div className="approval__stats">
              {plan.steps.length} steps &middot; {plan.summary.waypoints} wps
              {plan.summary.max_dist_m !== undefined &&
                <> &middot; {plan.summary.max_dist_m.toFixed(0)} m out</>}
              {plan.summary.alt_max_m !== undefined &&
                <> &middot; up to {plan.summary.alt_max_m.toFixed(0)} m</>}
            </div>
            <div className="drawer__actions">
              <button className="btn btn--ghost" onClick={() => setMissionState("planned")}>
                CANCEL
              </button>
              <button className="btn btn--primary" onClick={confirmExecute}>CONFIRM</button>
            </div>
          </div>
        )}

        {missionState === "executing" && (
          <button className="btn btn--danger btn--wide" onClick={abort}>ABORT MISSION</button>
        )}

        {(missionState === "completed" || missionState === "aborted") && (
          <button className="btn btn--ghost btn--wide" onClick={resetMission}>NEW MISSION</button>
        )}

        <div className="drawer__input-row">
          <textarea
            className="drawer__input"
            rows={1}
            placeholder={inputDisabled ? "" : "Describe a mission…"}
            value={input}
            disabled={inputDisabled}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
          />
          <button className="drawer__send" onClick={send} disabled={inputDisabled || !input.trim()}>
            &#x2191;
          </button>
        </div>
      </div>
    </div>
  );
}
