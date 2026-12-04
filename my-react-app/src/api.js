// Calls go to the FastAPI backend. In development the Vite proxy forwards them (see vite.config.js);
// a deployed build has no proxy, so set VITE_API_URL to the backend's public address when building.
const BASE = (import.meta.env.VITE_API_URL ?? "").replace(/\/+$/, "");

// `body` makes it a POST unless `method` says otherwise (PATCH, DELETE); `signal` lets a newer request cancel this one.
async function request(path, body, { method, signal } = {}) {
  let res;
  try {
    res = await fetch(BASE + path, {
      method: method ?? (body ? "POST" : "GET"),
      signal,
      ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
    });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new Error("offline", { cause: e });
  }
  if (!res.ok) {
    let detail = "";
    try { const d = (await res.json()).detail; detail = typeof d === "string" ? d : d?.[0]?.msg ?? ""; } catch { /* not JSON */ }
    const err = new Error(detail || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return res.status === 204 ? null : res.json();
}

export const getDrivers = () => request("/api/v1/drivers");

export async function getFleet() {
  const [drivers, trucks, trips, summary, health, facilities] = await Promise.all([
    getDrivers(), request("/api/v1/trucks"), request("/api/v1/trips"), request("/api/v1/dashboard/summary"), request("/health"),
    request("/api/v1/facilities").catch(() => []),
  ]);
  // Mother Hub names by facility id: a driver's or truck's home_hub_id is one of these.
  const hubNames = Object.fromEntries(facilities.filter((f) => f.tier === 1).map((f) => [f.id, f.name]));
  return { drivers, trucks, trips, summary, health, hubNames };
}

// Road geometry on the backend's imported OpenStreetMap graph; answers 503 until that graph has been imported.
export const networkRoute = (source, destination, from, to, preference = "fastest") => request("/routes/network", {
  source,
  destination,
  source_latitude: from[0],
  source_longitude: from[1],
  destination_latitude: to[0],
  destination_longitude: to[1],
  preference,
});

// Up to 3 genuinely different roads on the backend's imported OSM graph; answers 503 until that graph has been imported.
export const networkRouteAlternatives = (source, destination, from, to) => request("/routes/network/alternatives", {
  source,
  destination,
  source_latitude: from[0],
  source_longitude: from[1],
  destination_latitude: to[0],
  destination_longitude: to[1],
});

// Control-room messages and the route option assigned to each driver; `driverId` limits both to one driver.
export const getDispatch = (driverId) => request(`/api/v1/dispatch${driverId ? `?driver_id=${encodeURIComponent(driverId)}` : ""}`);
export const sendMessage = (driver_id, text) => request("/api/v1/messages", { driver_id, text });
export const markRead = (driver_id) => request("/api/v1/messages/read", { driver_id });
export const setPlan = (driver_id, pref) => request("/api/v1/plans", { driver_id, pref });
export const chooseRoute = (driver_id, pref) => request("/api/v1/driver-choice", { driver_id, pref });
export const getTrips = () => request("/api/v1/trips");
export const getTrucks = () => request("/api/v1/trucks");
// Add and soft-remove drivers and trucks; the backend answers 409 with a reason when a rule is broken.
export const getDriverProfile = (id) => request(`/api/v1/drivers/${encodeURIComponent(id)}/profile`);
export const addDriver = (body) => request("/api/v1/drivers", body);
export const addTruck = (body) => request("/api/v1/trucks", body);
export const removeDriver = (id) => request(`/api/v1/drivers/${encodeURIComponent(id)}`, undefined, { method: "DELETE" });
export const removeTruck = (id) => request(`/api/v1/trucks/${encodeURIComponent(id)}`, undefined, { method: "DELETE" });
// One parcel handed over on a trip, with the route option driven and the CO₂ that parcel's share of the trip saved.
export const deliverParcel = (trip_id, pref, co2_saved_kg) => request(`/api/v1/trips/${encodeURIComponent(trip_id)}/deliver`, { pref, co2_saved_kg });
// Customer orders. The backend reserves the order id, resolves the address against its catalogue,
// assigns an available driver and truck, and routes the order via its hubs.
export const getOrders = () => request("/api/orders");
export const suggestAddresses = (q, signal) => request(
  `/api/addresses?q=${encodeURIComponent(q)}&limit=8`,
  undefined,
  { signal },
);
// Fill the address box from a point clicked on the map (backend reverse geocoding).
export const reverseAddress = (latitude, longitude, signal) => request(
  `/api/addresses/reverse?lat=${latitude}&lon=${longitude}`,
  undefined,
  { signal },
);
export const getHubs = () => request("/api/hubs");
// Every facility (hubs, centres, stations); the order map marks the tier-1 mother hubs.
export const getFacilities = () => request("/api/v1/facilities");
// The address part of an order body: a catalogue id, pinned/suggested coordinates, or the typed text.
function orderAddressBody(address, landmark) {
  return {
    ...(landmark && landmark.trim() ? { landmark: landmark.trim() } : {}),
    customer_address: address.full_address,
    ...(address.id ? { address_id: address.id } : {}),
    ...(["openstreetmap", "map_pin"].includes(address.source) && Number.isFinite(address.latitude) && Number.isFinite(address.longitude)
      ? {
        osm_latitude: address.latitude,
        osm_longitude: address.longitude,
        osm_location_method: address.source === "map_pin" ? "map_pin" : "suggestion",
      }
      : {}),
  };
}

// Price preview for the form once the delivery location is known; nothing is created.
export const quoteOrder = ({ address, priority, landmark, signal }) => request("/api/orders/quote", {
  priority,
  ...orderAddressBody(address, landmark),
}, { signal });

export async function placeOrder({ customer_name, mobile_number, address, priority, landmark }) {
  const { order_id } = await request("/api/orders/generate", {});
  try {
    return await request("/api/orders", {
      order_id, customer_name, mobile_number, priority,
      ...orderAddressBody(address, landmark),
    });
  } catch (e) {
    // Give the reserved id back so it isn't left dangling; the original error is what matters.
    request(`/api/orders/${encodeURIComponent(order_id)}/reservation`, undefined, { method: "DELETE" }).catch(() => {});
    throw e;
  }
}
export const setOrderStatus = (order_id, order_status) => request(`/api/orders/${encodeURIComponent(order_id)}/status`, { order_status }, { method: "PATCH" });
// Turn-by-turn steps for an order's route (best effort; the backend needs the road service for these).
export const getOrderDirections = (order_id, signal) => request(`/api/orders/${encodeURIComponent(order_id)}/directions`, undefined, { signal });
