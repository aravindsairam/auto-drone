import { useEffect } from "react";
import { useStore } from "../store";
import type { WSMessage } from "../types";

// Ported from Vimanix: keep-alive defeats idle teardown of the client->server
// TCP half (the UI never sends on its own); the staleness watchdog force-
// reconnects if the server goes silent (telemetry normally arrives at 5 Hz).
const KEEPALIVE_MS = 15_000;
const STALE_LIMIT_MS = 8_000;
const STALE_CHECK_MS = 2_000;
const RECONNECT_INITIAL_MS = 500;
const RECONNECT_MAX_MS = 10_000;

export function useWebSocket() {
  const handleWs = useStore((s) => s.handleWs);
  const setConnected = useStore((s) => s.setConnected);

  useEffect(() => {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${protocol}//${window.location.host}/ws`;

    let cancelled = false;
    let ws: WebSocket | null = null;
    let reconnectDelay = RECONNECT_INITIAL_MS;
    let reconnectTimer: number | null = null;
    let staleTimer: number | null = null;
    let keepAliveTimer: number | null = null;
    let lastMessageAt = performance.now();

    const clearTimers = () => {
      if (staleTimer !== null) window.clearInterval(staleTimer);
      if (keepAliveTimer !== null) window.clearInterval(keepAliveTimer);
      staleTimer = keepAliveTimer = null;
    };

    const scheduleReconnect = () => {
      if (cancelled || reconnectTimer !== null) return;
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null;
        reconnectDelay = Math.min(reconnectDelay * 2, RECONNECT_MAX_MS);
        connect();
      }, reconnectDelay);
    };

    const connect = () => {
      if (cancelled) return;
      const socket = new WebSocket(url);
      ws = socket;
      lastMessageAt = performance.now();

      socket.onopen = () => {
        reconnectDelay = RECONNECT_INITIAL_MS;
        setConnected(true);
        keepAliveTimer = window.setInterval(() => {
          if (socket.readyState === WebSocket.OPEN) {
            socket.send(JSON.stringify({ type: "ping" }));
          }
        }, KEEPALIVE_MS);
        staleTimer = window.setInterval(() => {
          if (performance.now() - lastMessageAt > STALE_LIMIT_MS) {
            console.warn("[ws] stale — force reconnect");
            try { socket.close(4000, "stale"); } catch { scheduleReconnect(); }
          }
        }, STALE_CHECK_MS);
      };

      socket.onmessage = (event) => {
        lastMessageAt = performance.now();
        handleWs(JSON.parse(event.data) as WSMessage);
      };

      socket.onclose = () => {
        setConnected(false);
        clearTimers();
        scheduleReconnect();
      };
    };

    connect();

    return () => {
      cancelled = true;
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      clearTimers();
      if (ws) {
        ws.onopen = ws.onmessage = ws.onclose = null;
        ws.close();
      }
    };
  }, [handleWs, setConnected]);
}
