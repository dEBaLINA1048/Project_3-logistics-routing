import { useEffect, useState } from "react";
import L from "leaflet";

// Marker icons shared by every route map: a truck where the road starts, a home where it ends.
const svg = (paths) => `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`;
export const TRUCK_SVG = svg('<path d="M14 18V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v11a1 1 0 0 0 1 1h2"/><path d="M15 18H9"/><path d="M19 18h2a1 1 0 0 0 1-1v-3.65a1 1 0 0 0-.22-.62l-3.48-4.35A1 1 0 0 0 17.52 8H14"/><circle cx="17" cy="18" r="2"/><circle cx="7" cy="18" r="2"/>');
export const HOME_SVG = svg('<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/><path d="M10 21v-6h4v6"/>');

export const pin = (cls, html = "", size = 26) => L.divIcon({ className: "", html: `<div class="mk ${cls}">${html}</div>`, iconSize: [size, size], iconAnchor: [size / 2, size / 2] });
export const sourceIcon = (size = 28) => pin("mk-hub", TRUCK_SVG, size);
export const homeIcon = (size = 28) => pin("mk-drop", HOME_SVG, size);

// Point a fraction `f` of the way along a polyline, measured by distance.
export const along = (pts, f) => {
  const seg = pts.slice(1).map((p, i) => L.latLng(pts[i]).distanceTo(p));
  let d = seg.reduce((a, b) => a + b, 0) * Math.min(Math.max(f, 0), 1);
  for (let i = 0; i < seg.length; i++) {
    if (d <= seg[i]) {
      const k = seg[i] ? d / seg[i] : 0;
      return [pts[i][0] + (pts[i + 1][0] - pts[i][0]) * k, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * k];
    }
    d -= seg[i];
  }
  return pts[pts.length - 1];
};

// Demo drive: once an order is In transit the truck runs from the source to the home in a short, fixed time
// (the route's minutes, kept between 45 and 120 seconds). It starts when the order's status last changed, so the
// driver, the control room and the customer map all show the truck at the same place. Null when not In transit.
export function useTripProgress(order) {
  const [now, setNow] = useState(() => Date.now());
  const live = order?.order_status === "IN_TRANSIT";
  useEffect(() => {
    if (!live) return;
    const h = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(h);
  }, [live]);
  if (!live) return null;
  const raw = String(order.updated_at ?? "");
  const start = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(raw) ? raw : `${raw}Z`);
  if (!Number.isFinite(start)) return null;
  const seconds = Math.min(120, Math.max(45, order.estimated_travel_time_minutes ?? 60));
  return Math.min(Math.max((now - start) / (seconds * 1000), 0), 1);
}
