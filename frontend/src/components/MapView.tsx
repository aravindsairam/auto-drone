import { useEffect, useMemo, useRef } from "react";
import {
  AttributionControl, Circle, CircleMarker, MapContainer, Marker, Polygon, Polyline,
  Popup, TileLayer, Tooltip, useMap, useMapEvents,
} from "react-leaflet";
import type { Marker as LeafletMarker } from "leaflet";
import { divIcon } from "leaflet";
import { api, isApiError } from "../api";
import { useStore } from "../store";
import { FieldPanel } from "./FieldPanel";

// PX4 SITL default home (Zurich) — replaced by the first telemetry fix.
const FALLBACK_CENTER: [number, number] = [47.397742, 8.545594];

// Heading-oriented drone marker: CSS-rotated divIcon with a dark-outlined white
// triangle (nose), a white centre dot (exact GPS position) and a faint halo.
function makeDroneIcon(headingDeg: number) {
  return divIcon({
    className: "",
    html: `<div style="width:34px;height:34px;position:relative;transform:rotate(${headingDeg}deg)">
      <div style="position:absolute;top:0;left:50%;width:0;height:0;border-left:10px solid transparent;border-right:10px solid transparent;border-bottom:17px solid #0b0e14;transform:translateX(-50%)"></div>
      <div style="position:absolute;top:3px;left:50%;width:0;height:0;border-left:7px solid transparent;border-right:7px solid transparent;border-bottom:12px solid #ffffff;transform:translateX(-50%)"></div>
      <div style="position:absolute;top:50%;left:50%;width:10px;height:10px;background:#ffffff;border:2px solid #0b0e14;border-radius:50%;transform:translate(-50%,-50%);box-shadow:0 0 6px rgba(0,0,0,0.7)"></div>
      <div style="position:absolute;top:50%;left:50%;width:26px;height:26px;border:1px solid #ffffff;opacity:0.4;border-radius:50%;transform:translate(-50%,-50%)"></div>
    </div>`,
    iconSize: [34, 34],
    iconAnchor: [17, 17],
  });
}

// A line with a dark casing beneath it, so the monochrome track stays legible
// on light (street) basemaps as well as on dark satellite imagery. On dark
// tiles the casing blends away; on light tiles it gives the white line contrast.
function CasedPolyline({ positions, color, weight, opacity, dash }: {
  positions: [number, number][]; color: string; weight: number; opacity: number; dash?: string;
}) {
  return (
    <>
      <Polyline positions={positions} pathOptions={{
        color: "#0b0e14", weight: weight + 3, opacity: 0.5, dashArray: dash,
      }} />
      <Polyline positions={positions} pathOptions={{ color, weight, opacity, dashArray: dash }} />
    </>
  );
}

const CORNER_ICON = divIcon({
  className: "", html: '<div class="vertex vertex--corner"></div>',
  iconSize: [14, 14], iconAnchor: [7, 7],
});
const MID_ICON = divIcon({
  className: "", html: '<div class="vertex vertex--mid"></div>',
  iconSize: [12, 12], iconAnchor: [6, 6],
});

// Map clicks: append vertices in draw mode; look up a field otherwise.
function FieldInteraction() {
  useMapEvents({
    click(e) {
      const s = useStore.getState();
      if (s.fieldMode === "draw") {
        s.setDraftPolygon([...s.draftPolygon, [e.latlng.lat, e.latlng.lng]]);
        return;
      }
      if (s.fieldMode !== "idle" || s.activeField) return;
      if (s.missionState === "executing" || s.missionState === "confirming") return;
      s.setFieldNotice("Looking up field…");
      api.fieldLookup(e.latlng.lat, e.latlng.lng).then((res) => {
        const st = useStore.getState();
        if (st.fieldMode !== "idle" || st.activeField) return;
        if (isApiError(res)) {
          st.setFieldNotice(res.error);
        } else {
          st.setActiveField(res);
          st.setFieldNotice(null);
          st.setFieldStats(null);
        }
      });
    },
  });
  return null;
}

// Draw/edit overlay: draft ring + corner handles (draggable in edit mode,
// right-click removes) + midpoint handles (click inserts a corner).
function DraftEditor() {
  const fieldMode = useStore((s) => s.fieldMode);
  const draft = useStore((s) => s.draftPolygon);
  const setDraft = useStore((s) => s.setDraftPolygon);
  if (fieldMode === "idle" || draft.length === 0) return null;
  const editable = fieldMode === "edit";

  return (
    <>
      {draft.length >= 3 ? (
        <Polygon positions={draft} pathOptions={{
          color: "#e6edf3", weight: 2, dashArray: "6 4", fillOpacity: 0.06,
        }} />
      ) : draft.length === 2 ? (
        <Polyline positions={draft} pathOptions={{
          color: "#e6edf3", weight: 2, dashArray: "6 4",
        }} />
      ) : null}

      {draft.map((p, i) => (
        <Marker
          key={`corner-${i}`}
          position={p}
          icon={CORNER_ICON}
          draggable={editable}
          interactive={editable}
          eventHandlers={editable ? {
            dragend: (e) => {
              const ll = (e.target as LeafletMarker).getLatLng();
              const next = draft.slice();
              next[i] = [ll.lat, ll.lng];
              setDraft(next);
            },
            contextmenu: () => {
              if (draft.length > 3) setDraft(draft.filter((_, j) => j !== i));
            },
          } : {}}
        />
      ))}

      {editable && draft.length >= 3 && draft.map((p, i) => {
        const q = draft[(i + 1) % draft.length];
        const mid: [number, number] = [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2];
        return (
          <Marker
            key={`mid-${i}`}
            position={mid}
            icon={MID_ICON}
            eventHandlers={{
              click: () => {
                const next = draft.slice();
                next.splice(i + 1, 0, mid);
                setDraft(next);
              },
            }}
          />
        );
      })}
    </>
  );
}

// Centers the map on the drone exactly once (first telemetry fix) and exposes
// a one-shot recenter via `recenterRef` — the map never follows on its own, so
// the operator can pan/zoom freely.
function AutoCenter({ recenterRef }: { recenterRef: React.MutableRefObject<() => void> }) {
  const map = useMap();
  const telemetry = useStore((s) => s.telemetry);
  const centeredOnce = useRef(false);
  useEffect(() => {
    if (!telemetry || centeredOnce.current) return;
    map.setView([telemetry.lat, telemetry.lon], map.getZoom(), { animate: true });
    centeredOnce.current = true;
  }, [telemetry, map]);
  useEffect(() => {
    recenterRef.current = () => {
      const t = useStore.getState().telemetry;
      if (t) map.setView([t.lat, t.lon], map.getZoom(), { animate: true });
    };
  }, [map, recenterRef]);
  return null;
}

export function MapView() {
  const config = useStore((s) => s.config);
  const telemetry = useStore((s) => s.telemetry);
  const flownPath = useStore((s) => s.flownPath);
  const plan = useStore((s) => s.plan);
  const showPlanned = useStore((s) => s.showPlanned);
  const stepStatus = useStore((s) => s.stepStatus);
  const activeField = useStore((s) => s.activeField);
  const fieldMode = useStore((s) => s.fieldMode);
  const recenterRef = useRef<() => void>(() => {});

  const droneIcon = useMemo(
    () => (telemetry ? makeDroneIcon(telemetry.heading_deg) : null),
    [telemetry],
  );

  const home: [number, number] | null = telemetry
    ? [telemetry.home_lat ?? telemetry.lat, telemetry.home_lon ?? telemetry.lon]
    : null;

  // Planned path split: waypoints of completed steps render solid, the rest
  // dashed. wp_count per step maps steps onto the flat waypoint list.
  const { completed, remaining, stepMarkers } = useMemo(() => {
    if (!plan || !showPlanned || plan.waypoints.length === 0) {
      return { completed: [], remaining: [], stepMarkers: [] } as {
        completed: [number, number][];
        remaining: [number, number][];
        stepMarkers: { pos: [number, number]; label: string; tip: string }[];
      };
    }
    const coords = plan.waypoints.map((w) => [w.lat, w.lon] as [number, number]);

    let splitIdx = 0;
    for (let i = 0; i < plan.steps.length; i++) {
      if (stepStatus[i] !== "completed") break;
      splitIdx += plan.steps[i].wp_count;
    }

    const stepMarkers: { pos: [number, number]; label: string; tip: string }[] = [];
    let cum = 0;
    plan.steps.forEach((step, i) => {
      cum += step.wp_count;
      if (step.wp_count > 0 && cum <= coords.length) {
        stepMarkers.push({
          pos: coords[cum - 1],
          label: String(i + 1),
          tip: `${i + 1}. ${step.action}`,
        });
      }
    });

    return {
      completed: coords.slice(0, splitIdx),
      remaining: coords.slice(Math.max(0, splitIdx - 1)),
      stepMarkers,
    };
  }, [plan, showPlanned, stepStatus]);

  return (
    <div className="map-panel">
      <MapContainer
        center={home ?? FALLBACK_CENTER}
        zoom={17}
        scrollWheelZoom={true}
        zoomControl={false}
        attributionControl={false}
        style={{ height: "100%", width: "100%" }}
      >
        <TileLayer
          attribution="Esri"
          url={config?.tile_url ??
            "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"}
        />
        <AttributionControl position="bottomleft" prefix={false} />
        <AutoCenter recenterRef={recenterRef} />
        <FieldInteraction />
        <DraftEditor />

        {/* Selected field boundary (hidden while its shape is being edited) */}
        {activeField && fieldMode !== "edit" && (
          <Polygon
            positions={activeField.polygon}
            pathOptions={{
              color: activeField.source === "ftw" ? "#e3b341" : "#e6edf3",
              weight: 2, fillOpacity: 0.06,
            }}
          >
            <Tooltip sticky>{activeField.name} · {activeField.area_ha.toFixed(2)} ha</Tooltip>
          </Polygon>
        )}

        {/* Geofence cylinder (horizontal footprint) + home */}
        {home && config && (
          <Circle
            center={home}
            radius={config.geofence.max_radius_from_home_m}
            pathOptions={{ color: "#e3b341", weight: 2, dashArray: "6 6", fillOpacity: 0.03 }}
          />
        )}
        {home && (
          <CircleMarker
            center={home}
            radius={6}
            pathOptions={{ color: "#ffffff", fillColor: "#ffffff", fillOpacity: 0.9, weight: 2 }}
          >
            <Tooltip direction="top" offset={[0, -8]}>Home</Tooltip>
          </CircleMarker>
        )}

        {/* Actual flown path */}
        {flownPath.length > 1 && (
          <CasedPolyline positions={flownPath} color="#d1d5db" weight={3} opacity={0.95} />
        )}

        {/* Planned path — completed (solid) vs remaining (dashed) */}
        {completed.length > 1 && (
          <CasedPolyline positions={completed} color="#e6edf3" weight={3} opacity={0.95} />
        )}
        {remaining.length > 1 && (
          <CasedPolyline positions={remaining} color="#e6edf3" weight={2} opacity={0.85} dash="8 6" />
        )}
        {stepMarkers.map((m, i) => (
          <CircleMarker
            key={`step-${i}`}
            center={m.pos}
            radius={5}
            pathOptions={{ color: "#d1d5db", fillColor: "#0b0e14", fillOpacity: 0.9, weight: 2 }}
          >
            <Tooltip direction="top" offset={[0, -8]}>{m.tip}</Tooltip>
          </CircleMarker>
        ))}

        {/* Drone marker */}
        {telemetry && droneIcon && (
          <Marker position={[telemetry.lat, telemetry.lon]} icon={droneIcon}>
            <Popup>
              lat {telemetry.lat.toFixed(6)}<br />
              lon {telemetry.lon.toFixed(6)}<br />
              alt {telemetry.alt_m.toFixed(1)} m<br />
              hdg {telemetry.heading_deg.toFixed(0)}&deg;
            </Popup>
          </Marker>
        )}
      </MapContainer>

      <div className="map-fade" />

      <FieldPanel />

      <button
        className="recenter"
        onClick={() => recenterRef.current()}
        title="Center the map on the drone"
      >
        &#8982; DRONE
      </button>
    </div>
  );
}
