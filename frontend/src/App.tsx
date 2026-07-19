import { useEffect, useState } from "react";
import { api } from "./api";
import { useStore } from "./store";
import { useWebSocket } from "./hooks/useWebSocket";
import { ChatPanel } from "./components/ChatPanel";
import { EventLog } from "./components/EventLog";
import { FlightButtons } from "./components/FlightButtons";
import { GeofenceToast } from "./components/GeofenceToast";
import { HudGauges } from "./components/HudGauges";
import { KillButton } from "./components/KillButton";
import { MapView } from "./components/MapView";
import { TelemetryBar } from "./components/TelemetryBar";

// Full-bleed satellite map with floating glass overlays. `chatOpen`/`logOpen`
// are the only UI-local state; everything else lives in the Zustand store.
export default function App() {
  const setConfig = useStore((s) => s.setConfig);
  const connected = useStore((s) => s.connected);
  useWebSocket();

  const [chatOpen, setChatOpen] = useState(true);
  const [logOpen, setLogOpen] = useState(false);

  useEffect(() => {
    api.config().then(setConfig).catch(() => console.error("config fetch failed"));
  }, [setConfig]);

  return (
    <div className="dash">
      <MapView />

      <div className="statusbar">
        <div className="glass brand-pill">
          <span className="brand">
            <span className="brand__lead">AUTO</span>DRONE
          </span>
          <span
            className="link-chip"
            style={{ color: connected ? "var(--accent-3)" : "var(--danger)" }}
          >
            <span className="link-chip__dot" />
            {connected ? "LINK" : "NO LINK"}
          </span>
        </div>
        <TelemetryBar />
        <FlightButtons />
        <KillButton />
      </div>

      <GeofenceToast chatOpen={chatOpen} />

      {chatOpen ? (
        <ChatPanel onCollapse={() => setChatOpen(false)} />
      ) : (
        <button className="drawer-tab" onClick={() => setChatOpen(true)}>
          MISSION &#x276F;
        </button>
      )}

      <HudGauges />

      <EventLog
        chatOpen={chatOpen}
        logOpen={logOpen}
        onToggleLog={() => setLogOpen((o) => !o)}
      />
    </div>
  );
}
