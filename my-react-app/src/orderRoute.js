// Helpers for drawing and navigating an order's route.

// The stops of the route the backend chose for an order (its saved options carry the hub coordinates).
export const chosenStops = (o) => {
  const want = o.route_type === "STANDARD" ? "SHORTEST" : "FASTEST";
  const opt = o.route_options?.find((r) => r.recommendations?.includes(want)) ?? o.route_options?.[0];
  return opt?.stops ?? [];
};

// Direction arrows along a route: one every ~`gap` points, turned to the way the road runs.
const bearing = ([lat1, lon1], [lat2, lon2]) => {
  const r = Math.PI / 180, dl = (lon2 - lon1) * r;
  const y = Math.sin(dl) * Math.cos(lat2 * r);
  const x = Math.cos(lat1 * r) * Math.sin(lat2 * r) - Math.sin(lat1 * r) * Math.cos(lat2 * r) * Math.cos(dl);
  return ((Math.atan2(y, x) / r) + 360) % 360;
};
export const routeArrows = (line, count = 8) => {
  if (!line || line.length < 3) return [];
  const gap = Math.max(1, Math.floor(line.length / (count + 1)));
  const out = [];
  for (let i = gap; i < line.length - 1; i += gap) {
    const a = line[i], b = line[Math.min(i + 3, line.length - 1)];
    if (a[0] !== b[0] || a[1] !== b[1]) out.push({ at: a, deg: bearing(a, b) });
  }
  return out;
};

// The order a driver should be heading to now: one already on the road, else the oldest still waiting.
export const currentOrder = (orders) =>
  orders.find((o) => o.order_status === "IN_TRANSIT")
  ?? [...orders].reverse().find((o) => o.order_status === "ASSIGNED")
  ?? null;

// A plain Google Maps directions link (no key). With no origin, Google starts from the phone's live location.
// Google Maps directions following a drawn route: up to 8 evenly spaced waypoints keep it on the same road.
export const mapsUrlForLine = (line) => {
  if (!line || line.length < 2) return null;
  const pts = [];
  const hops = Math.min(8, line.length - 2);
  for (let i = 1; i <= hops; i++) pts.push(line[Math.round((i * (line.length - 1)) / (hops + 1))]);
  const at = (p) => `${p[0]},${p[1]}`;
  const params = new URLSearchParams({ api: "1", origin: at(line[0]), destination: at(line[line.length - 1]), travelmode: "driving" });
  if (pts.length) params.set("waypoints", pts.map(at).join("|"));
  return `https://www.google.com/maps/dir/?${params}`;
};

export const googleMapsUrl = (o) => {
  const stops = chosenStops(o);
  const sub = stops.find((s) => s.stop_type === "SUBHUB");
  const params = new URLSearchParams({
    api: "1",
    destination: `${o.customer_latitude},${o.customer_longitude}`,
    travelmode: "driving",
  });
  if (sub) params.set("waypoints", `${sub.latitude},${sub.longitude}`);
  return `https://www.google.com/maps/dir/?${params}`;
};


// An Assigned order has no trip yet (the trip starts at In transit). Show it as a planned one-parcel trip so the
// driver's screen and the control room's planning panel both have a road map to work with. Display only.
export const plannedTrip = (o) => ({
  id: `TRP-${o.order_id.replace(/^ORD-/, "")}`, driver_id: o.assigned_driver_id, truck_id: o.assigned_truck_id,
  source: o.mother_hub_name ?? "", destination: o.customer_address ?? "",
  route_name: `${o.order_id}: ${[o.mother_hub_name, o.subhub_name, (o.customer_address ?? "").split(",")[0]].filter(Boolean).join(" → ")}`,
  status: "planned", parcels_total: 1, parcels_delivered: 0, tracking_code: o.order_id, order: o,
  estimated_travel_time_minutes: o.estimated_travel_time_minutes,
});
export const withPlannedTrips = (trips, orders) => [...trips, ...orders
  .filter((o) => o.order_status === "ASSIGNED" && o.assigned_driver_id && !trips.some((x) => x.tracking_code === o.order_id))
  .map(plannedTrip)];
