import { useEffect, useMemo, useState } from "react";
import { networkRoute, networkRouteAlternatives } from "./api";
import { locate, regionOf } from "./data/places";

// One request per distinct key for the life of the page; a failed request is forgotten so it can be retried.
const cache = new Map();
function cached(key, load) {
  let p = cache.get(key);
  if (!p) {
    p = load();
    cache.set(key, p);
    p.catch(() => cache.delete(key));
  }
  return p;
}
function useCached(key, load) {
  const [state, setState] = useState({ key: null });
  useEffect(() => {
    if (!key) return;
    let live = true;
    cached(key, load).then((data) => live && setState({ key, data }), (error) => live && setState({ key, error }));
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` encodes everything `load` reads
  }, [key]);
  return state.key === key ? state : {};
}

// Route options in slider order, and the colour each is drawn in.
export const PREFS = ["fastest", "balanced", "greenest"];
export const PREF_COLOR = { fastest: "#D0342C", balanced: "#3F51B5", greenest: "#2E8B57" };

/* ---------- candidate roads ---------- */

const OSRM = "https://router.project-osrm.org/route/v1/driving/";
const toLine = (coords) => coords.map(([lng, lat]) => [lat, lng]);

async function osrm(points, alternatives = false) {
  const path = points.map(([lat, lng]) => `${lng},${lat}`).join(";");
  const res = await fetch(`${OSRM}${path}?overview=full&geometries=geojson${alternatives ? "&alternatives=3" : ""}`);
  const json = await res.json();
  if (json.code !== "Ok") throw new Error(json.code);
  return json.routes.map((r) => ({ line: toLine(r.geometry.coordinates), km: r.distance / 1000, min: r.duration / 60 }));
}

// A point beside the midpoint of from→to, `off` × the trip's length to one side (negative: the other side),
// so a route forced through it takes a different road.
function detour(from, to, off) {
  const k = Math.cos(((from[0] + to[0]) / 2) * Math.PI / 180); // degrees of longitude shrink away from the equator
  const dy = to[0] - from[0], dx = (to[1] - from[1]) * k;
  return [(from[0] + to[0]) / 2 + off * dx, (from[1] + to[1]) / 2 - (off * dy) / k];
}

const haversine = (a, b) => {
  const r = Math.PI / 180, s = Math.sin((b[0] - a[0]) * r / 2) ** 2 + Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin((b[1] - a[1]) * r / 2) ** 2;
  return 12742 * Math.asin(Math.sqrt(s));
};

// Up to five genuinely different roads between two places, fastest first.
async function loadCandidates(trip, from, to) {
  let via = "backend", found;
  try {
    // The backend's imported OpenStreetMap graph, when there is one: up to 3 genuinely different roads.
    const got = await networkRouteAlternatives(trip.source, trip.destination, from, to);
    if (!got.routes?.length) throw new Error("no alternatives");
    found = got.routes.map((r) => ({ line: r.geometry, km: r.distance_km, min: r.posted_speed_travel_time_minutes }));
  } catch {
    try {
      // Older backend without the alternatives endpoint: its fastest and its shortest road.
      const got = await Promise.all(["fastest", "shortest"].map((p) => networkRoute(trip.source, trip.destination, from, to, p)));
      found = got.map((r) => ({ line: r.geometry, km: r.distance_km, min: r.posted_speed_travel_time_minutes }));
    } catch {
      via = "osrm";
      // The router's own alternatives plus detours to either side; a second, wider and narrower round only if needed.
      const ask = (offs, alt) => Promise.allSettled([...(alt ? [osrm([from, to], true)] : []), ...offs.map((o) => osrm([from, detour(from, to, o), to]))])
        .then((tries) => tries.flatMap((x) => (x.status === "fulfilled" ? x.value : [])));
      found = await ask([0.12, -0.12], true);
      if (distinct(found).length < 4) found = found.concat(await ask([0.03, -0.03, 0.06, -0.06, 0.2, -0.2, 0.3, -0.3]));
    }
  }
  if (!found.length) {
    const km = haversine(from, to) * 1.3; // rough road length when no router answers
    return { via: "straight", roads: [{ line: [from, to], km, min: (km / 40) * 60 }] };
  }
  // The backend already screens its alternatives, so only near-duplicates are dropped here; the others are shown as real roads.
  return { via, roads: (via === "backend" ? distinct(found, 4.5, 4) : distinct(found)).slice(0, 5) };
}

// Fastest first, without near-duplicates or roads far longer or slower than the fastest.
function distinct(found, kmCap = 1.4, minCap = 1.6) {
  const sorted = [...found].sort((a, b) => a.min - b.min), best = sorted[0], roads = [];
  for (const r of sorted) {
    const same = roads.some((x) => Math.abs(x.km - r.km) / x.km < 0.015 && Math.abs(x.min - r.min) / x.min < 0.015);
    if (!same && r.km <= best.km * kmCap && r.min <= best.min * minCap) roads.push(r);
  }
  return roads;
}

/* ---------- time, fuel and CO₂ per road ---------- */

// Litres per km for an empty vehicle at a steady 50 km/h; payload and speed scale it.
const BASE_RATE = { mini_truck: 0.08, van: 0.09, truck: 0.2 };
const CO2_PER_LITRE = 2.68; // kg CO₂ per litre of diesel

// Average speeds are capped by the kind of area: city traffic crawls, highways flow freer than towns but
// rarely at the posted limit. Times below use the capped speed; fuel per km is lowest near 50 km/h.
const AREA_CAP = { urban: 20, industrial: 30, hilly: 25, rural: 45 };

// Real numbers for one road driven normally: time from its distance at the area-capped speed, fuel from both.
function drive(road, truck, pref, region) {
  const posted = Math.max(road.km / (road.min / 60), 10); // average km/h at posted speeds
  const v = Math.min(posted, AREA_CAP[region] ?? 30);
  const minutes = (road.km / v) * 60;
  const rate = (BASE_RATE[truck?.vehicle_type] ?? 0.15) * (1 + (truck?.Payload ?? 0) / 30000);
  const fuel = road.km * rate * (1 + 0.00012 * (v - 50) ** 2); // fuel use per km is lowest near 50 km/h
  return {
    pref, line: road.line,
    raw: { min: minutes, co2: fuel * CO2_PER_LITRE }, // unrounded, for comparing options
    km: +road.km.toFixed(1),
    min: Math.round(minutes),
    fuel: +fuel.toFixed(fuel < 10 ? 2 : 1), // small trips need the extra digit to tell options apart
    co2: +(fuel * CO2_PER_LITRE).toFixed(fuel * CO2_PER_LITRE < 10 ? 2 : 1),
  };
}

// The three options are genuinely different roads, best first: Optimised is the quickest road (on these roads also the
// least fuel and CO₂), Balanced and Longest are the next real alternatives. With fewer than three different roads the
// nearest one repeats, and the screen says so instead of pretending there are three.
// Optimised is the road with the least time (as shown, at the area's speed); a tie goes to the least fuel, then CO₂.
// Balanced and Longest are the next roads in that order. Every screen ranks roads with this one rule.
export function rankRoads(roads, region) {
  const key = (r) => { const d = drive(r, null, "fastest", region); return [Math.round(d.raw.min), d.raw.co2, d.raw.min]; };
  return [...roads].sort((a, b) => { const x = key(a), y = key(b); return x[0] - y[0] || x[1] - y[1] || x[2] - y[2]; });
}

function buildOptions(roads, truck, region) {
  const shown = rankRoads(roads, region).slice(0, 3);
  const pick = (i) => shown[Math.min(i, shown.length - 1)];
  return {
    fastest: drive(pick(0), truck, "fastest", region),
    balanced: drive(pick(1), truck, "balanced", region),
    greenest: drive(pick(2), truck, "greenest", region),
  };
}

export const option = (data, pref) => data.options[pref];

// The recommended road is the Optimised one: it is the quickest and, on these roads, also the least fuel and CO₂.
// The reason line differs for a priority delivery (the deadline) and a normal one (the savings).
export const recommendedPref = () => "fastest";
export const recReasonKey = (priority) => (priority && priority !== "NORMAL" ? "rec.priority" : "rec.normal");

// A trip made for a customer order (the trip carries `order`, attached in App) already has real roads:
// the routes the backend saved for the order (via each sub-hub, or direct alternatives). Null otherwise.
function orderRoads(order) {
  const roads = (order?.route_options ?? []).filter((o) => o.geometry?.length > 1)
    .map((o) => ({ line: o.geometry, km: o.distance_km, min: o.duration_minutes }));
  if (!roads.length && order?.route_coordinates?.length > 1) {
    roads.push({ line: order.route_coordinates, km: order.route_distance_km, min: order.estimated_travel_time_minutes });
  }
  return roads.length ? distinct(roads) : null;
}
// The order's saved roads, ranked the same way as the planner and the driver screen (Optimised first).
export function orderLines(order, region) {
  const roads = orderRoads(order);
  return roads ? rankRoads(roads, region).slice(0, 3).map((r) => r.line) : [];
}
const orderKey = (order) => (order ? `${order.order_id}|${order.route_coordinates?.length ?? 0}|${order.route_options?.length ?? 0}` : null);

/** Candidate roads for a trip, plus fastest / balanced / greenest options worked out for its truck. */
export function loadRoutes(trip, truck) {
  const own = orderRoads(trip?.order);
  if (own) return Promise.resolve({ from: own[0].line[0], to: own[0].line.at(-1), via: "backend", roads: own, options: buildOptions(own, truck, regionOf(trip)) });
  const from = locate(trip?.source), to = locate(trip?.destination);
  if (!from || !to || String(from) === String(to)) return Promise.resolve(null);
  return cached(`roads|${from}|${to}`, () => loadCandidates(trip, from, to))
    .then(({ via, roads }) => ({ from, to, via, roads, options: buildOptions(roads, truck, regionOf(trip)) }));
}

// The same, as a hook. Returns null when the trip's places can't be located; `data` is missing while roads load.
export function useRoutes(trip, truck) {
  // Keyed on the order's identity, not the object: a poll returns a fresh copy every few seconds and the map must not jump.
  const key = orderKey(trip?.order);
  const own = useMemo(() => orderRoads(trip?.order), [key]); // eslint-disable-line react-hooks/exhaustive-deps
  const from = own ? own[0].line[0] : locate(trip?.source), to = own ? own[0].line.at(-1) : locate(trip?.destination);
  const ok = from && to && String(from) !== String(to);
  const { data: fetched, error } = useCached(ok && !own ? `roads|${from}|${to}` : null, () => loadCandidates(trip, from, to));
  const found = useMemo(() => (own ? { via: "backend", roads: own } : fetched), [own, fetched]);
  const vt = truck?.vehicle_type, payload = truck?.Payload, region = regionOf(trip);
  return useMemo(() => {
    if (!ok) return null;
    if (!found) return { from, to, via: error ? "straight" : "loading", roads: [{ line: [from, to] }], error };
    return { from, to, via: found.via, roads: found.roads, options: buildOptions(found.roads, { vehicle_type: vt, Payload: payload }, region) };
  }, [ok, from, to, found, error, vt, payload, region]);
}
