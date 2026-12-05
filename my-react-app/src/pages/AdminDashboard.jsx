import { useMemo, useRef, useState } from "react";
import { ClipboardList, Info, Navigation, PackageCheck, Route, Star, Truck, Users, Warehouse } from "lucide-react";
import { regionOf, tripFor } from "../data/places";
import CarbonToasts from "../components/CarbonToasts";
import DriverCard from "../components/DriverCard";
import OrdersPanel from "../components/OrdersPanel";
import PlannerPanel from "../components/PlannerPanel";
import { AddFleetForm, RemoveButton } from "../components/FleetForms";
import TableTools from "../components/TableTools";
import { Title, Stat, Status, Region } from "../components/ui";
import { useRoutes } from "../hooks";
import { removeDriver, removeTruck } from "../api";
import { useT } from "../i18n";

const TABS = ["overview", "orders", "drivers", "trucks", "trips"];
const STATUSES = { drivers: ["on_duty", "off_duty"], trucks: ["on_road", "garage", "idle"], trips: ["planned", "in_progress", "completed", "cancelled"] };
const initials = (name) => name.split(" ").map((w) => w[0]).join("");
const matches = (q, ...fields) => !q || fields.some((f) => f && String(f).toLowerCase().includes(q));
const pct = (x) => (x.parcels_total ? (x.parcels_delivered / x.parcels_total) * 100 : 0);
const dash = <span className="dash">—</span>;

// Every record shown here comes from the backend; ids on a trip may point at a driver or truck that isn't in the lists.
export default function AdminDashboard({ drivers, trucks, hubNames = {}, reloadFleet = () => {}, trips: realTrips, summary, plans, driverChoices = {}, assignPlan, notes, sendNote, deliveries, orders, place, setStatus }) {
  const t = useT();
  // An order that is Assigned has no trip yet (the trip starts at In transit). Show it as a planned one-parcel trip
  // so the driver's row and the planning panel (with the road map) work before the driver starts. Display only.
  const trips = useMemo(() => [...realTrips, ...orders
    .filter((o) => o.order_status === "ASSIGNED" && o.assigned_driver_id && !realTrips.some((x) => x.tracking_code === o.order_id))
    .map((o) => ({
      id: `TRP-${o.order_id.replace(/^ORD-/, "")}`, driver_id: o.assigned_driver_id, truck_id: o.assigned_truck_id,
      source: o.mother_hub_name ?? "", destination: o.customer_address ?? "",
      route_name: `${o.order_id}: ${[o.mother_hub_name, o.subhub_name, (o.customer_address ?? "").split(",")[0]].filter(Boolean).join(" → ")}`,
      status: "planned", parcels_total: 1, parcels_delivered: 0, tracking_code: o.order_id, order: o,
      estimated_travel_time_minutes: o.estimated_travel_time_minutes,
    }))], [realTrips, orders]);
  const [tab, setTab] = useState("overview");
  const [planFor, setPlanFor] = useState(() => (drivers.find((d) => tripFor(trips, d.id)) ?? drivers[0])?.id); // driver shown in the planning panel
  const panel = useRef(null);
  const [cardFor, setCardFor] = useState(null); // driver whose profile card is open
  const [query, setQuery] = useState("");
  const [only, setOnly] = useState("all");
  const openTab = (k) => { setTab(k); setQuery(""); setOnly("all"); };

  const running = realTrips.filter((x) => x.status === "in_progress");
  const onboard = running.reduce((s, x) => s + x.parcels_total - x.parcels_delivered, 0);
  const delivered = realTrips.reduce((s, x) => s + x.parcels_delivered, 0);
  // The customer order a driver or truck is currently carrying (assigned or in transit), newest first.
  const liveOrder = (match) => orders.find((o) => ["ASSIGNED", "IN_TRANSIT"].includes(o.order_status) && match(o));
  const orderCell = (o) => {
    if (!o) return dash;
    const st = o.order_status === "IN_TRANSIT" ? "ASSIGNED" : o.order_status; // admin UI shows Assigned until Delivered/Cancelled
    return <><span className={`tag ${st === "ASSIGNED" ? "gold" : ""}`}>{t(`ost.${st}`)}</span><small>{o.order_id}</small><small>{t.d([o.mother_hub_name, o.subhub_name].filter(Boolean).join(" → "))}</small></>;
  };
  const driverOf = (id) => drivers.find((d) => d.id === id);
  const truckOf = (id) => trucks.find((x) => x.id === id);
  const planned = driverOf(planFor);
  const vehicle = (v) => { const k = `vt.${v}`, label = t(k); return label === k ? v : label; }; // unknown types show as stored
  const person = (d, id) => (d
    ? <span className="person"><span className="avatar sm">{initials(t.d(d.name))}</span><span><button className="name-link" onClick={() => setCardFor(d.id)}>{t.d(d.name)}</button><small>{d.id}</small></span></span>
    : id || dash);
  const parcels = (x) => <><small>{t("ofDelivered", { d: x.parcels_delivered, n: x.parcels_total })}</small><div className="bar"><i style={{ width: `${pct(x)}%` }} /></div></>;
  const q = query.trim().toLowerCase();
  const shown = (rows, search) => rows.filter((x) => { const s = search(x); return (only === "all" || x.status === only) && matches(q, ...s, ...s.map(t.d)); });
  const tools = (rows, placeholder) => (
    <TableTools {...{ query, setQuery, placeholder, value: only, setValue: setOnly }}
      filters={[["all", t("all"), rows.length], ...STATUSES[tab].map((k) => [k, t(`status.${k}`), rows.filter((x) => x.status === k).length])]} />
  );
  // One block per Mother Hub (in the order the backend lists them); rows with no hub go in a last block.
  const hubIds = Object.keys(hubNames);
  const groupByHub = (rows) => {
    const groups = hubIds.map((id) => [id, rows.filter((x) => x.home_hub_id === id)]);
    const rest = rows.filter((x) => !hubNames[x.home_hub_id]);
    return rest.length ? [...groups, ["", rest]] : groups;
  };
  const filtering = !!q || only !== "all";
  const hubBlocks = (kind, rows, head, row, cols) => groupByHub(rows).filter(([id, list]) => list.length || (id && !filtering)).map(([id, list]) => {
    const all = kind === "driver" ? drivers : trucks;
    return (
      <section className="hub-block" key={id || "none"}>
        <div className="hub-head">
          <h3>{id ? t.d(hubNames[id]) : t("fleet.noHub")}</h3>
          <small>{t(kind === "driver" ? "fleet.nDrivers" : "fleet.nTrucks", { n: all.filter((x) => (x.home_hub_id ?? "") === id || (!id && !hubNames[x.home_hub_id])).length })}</small>
          {id && <AddFleetForm kind={kind} hub={id} {...{ drivers, trucks, hubNames }} onDone={reloadFleet} />}
        </div>
        <table><thead>{head}</thead><tbody>{list.length ? list.map(row) : noRows(cols)}</tbody></table>
      </section>
    );
  });
  const noRows = (cols) => <tr><td colSpan={cols} className="empty-row">{t("noMatch")}</td></tr>;
  const driverRows = shown(drivers, (d) => [d.id, d.name, d.phone, d.licence_number, d.truck_id, d.route_name, hubNames[d.home_hub_id]]);
  const truckRows = shown(trucks, (x) => [x.id, x.registration_number, x.vehicle_type, x.route_name, driverOf(x.driver_id)?.name, hubNames[x.home_hub_id]]);
  const tripRows = shown(realTrips, (x) => [x.id, x.driver_id, x.truck_id, x.route_name, x.source, x.destination, driverOf(x.driver_id)?.name]);
  // Planning lives beside the fleet table, so "Plan" from any tab jumps to the overview and brings the panel into view.
  const plan = (id) => {
    setPlanFor(id);
    if (tab !== "overview") openTab("overview");
    requestAnimationFrame(() => panel.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }));
  };
  const planBtn = (id) => {
    const on = tab === "overview" && planFor === id;
    return <button className={`ghost-btn ${on ? "on" : ""}`} aria-pressed={on} onClick={() => plan(id)}><Route size={14} />{t("plan.btn")}</button>;
  };


  return (
    <main className="wrap">
      <CarbonToasts {...{ drivers, trips: realTrips, trucks, plans, deliveries }} />
      <nav className="tabs">{TABS.map((k) => <button key={k} className={tab === k ? "on" : ""} onClick={() => openTab(k)}>{t(`tab.${k}`)}</button>)}</nav>

      {cardFor && <DriverCard driverId={cardFor} hubNames={hubNames} truck={truckOf(driverOf(cardFor)?.truck_id)} onClose={() => setCardFor(null)} />}

      {tab === "overview" && (<>
        <section className="stats">
          <Stat icon={Users} accent="var(--indigo)" label={t("stat.drivers")} value={summary.drivers_total} sub={t("stat.onDuty", { n: summary.drivers_on_duty })} />
          <Stat icon={Truck} accent="var(--saffron)" label={t("stat.trucks")} value={summary.trucks_total} sub={t("stat.fleet")} />
          <Stat icon={Warehouse} accent="var(--mute)" label={t("stat.garage")} value={summary.trucks_in_garage} sub={t("stat.idle", { n: summary.trucks_total - summary.trucks_in_garage - summary.trucks_on_road })} />
          <Stat icon={Navigation} accent="var(--peacock)" label={t("stat.road")} value={summary.trucks_on_road} sub={t("stat.live")} />
          <Stat icon={PackageCheck} accent="var(--green)" label={t("stat.delivered")} value={delivered} sub={t("stat.onboard", { n: onboard })} />
          <Stat icon={ClipboardList} accent="var(--gold)" label={t("stat.trips")} value={running.length} sub={t("stat.tripsDone", { n: realTrips.filter((x) => x.status === "completed").length })} />
        </section>

        <div className="ov">
          <div className="card">
            <Title>{t("fleet.title")}</Title>
            <table>
              <thead><tr><th>{t("th.truck")}</th><th>{t("th.driver")}</th><th>{t("th.parcels")}</th><th>{t("th.route")}</th><th /></tr></thead>
              <tbody>
                {trucks.map((x) => {
                  // A truck out on a customer order has no permanent driver; show whoever is driving its trip.
                  const trip = running.find((y) => y.truck_id === x.id) ?? trips.find((y) => y.status === "planned" && y.truck_id === x.id && y.tracking_code), d = driverOf(x.driver_id) ?? driverOf(trip?.driver_id);
                  return (
                    <tr key={x.id} className={d && d.id === planFor ? "sel" : ""} onClick={() => d && plan(d.id)} style={{ cursor: d ? "pointer" : undefined }}>
                      <td><b>{x.id}</b><small>{x.registration_number}</small></td>
                      <td>{d ? t.d(d.name) : <Status v={x.status} />}</td>
                      <td>{(() => {
                        // Customer-order trips finish as soon as the parcel is delivered, so add each driver's finished order parcels to the row.
                        const done = d ? trips.filter((y) => y.driver_id === d.id && y.tracking_code && y.status === "completed") : [];
                        if (!trip && !done.length) return dash;
                        const all = [...(trip ? [trip] : []), ...done];
                        return parcels({ parcels_delivered: all.reduce((a, y) => a + y.parcels_delivered, 0), parcels_total: all.reduce((a, y) => a + y.parcels_total, 0) });
                      })()}</td>
                      <td>{t.d(x.route_name) || dash}</td>
                      <td className="end">{d && planBtn(d.id)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="ov-side" ref={panel}>
            {planned && <PlannerPanel key={planFor} orders={orders} driver={planned} truck={truckOf(tripFor(trips, planFor)?.truck_id ?? planned.truck_id)} trip={tripFor(trips, planFor)} plan={plans[planFor]} driverChoice={driverChoices[planFor]} {...{ assignPlan, notes, sendNote }} />}
          </div>
        </div>
      </>)}

      {tab === "orders" && <OrdersPanel {...{ orders, place, setStatus, plan, driverChoices }} />}

      {tab === "drivers" && (
        <div className="card scroll"><Title>{t("roster.title")}</Title>
          {tools(drivers, t("search.drivers"))}
          {hubBlocks("driver", driverRows, <tr><th>{t("th.name")}</th><th>{t("th.phone")} / {t("th.licence")}</th><th>{t("th.exp")} / {t("th.rating")}</th><th>{t("th.truck")}</th><th>{t("th.order")}</th><th>{t("th.status")}</th><th /></tr>, (d) => (
              <tr key={d.id}><td>{person(d)}</td>
                <td>{d.phone}<small>{d.licence_number}</small></td>
                <td><span className="rating"><Star size={13} className="star" fill="currentColor" />{d.rating}</span><small>{t("yrs", { n: d.experience_years })}</small></td>
                <td>{d.truck_id ? <>{d.truck_id}<small>{truckOf(d.truck_id)?.registration_number}</small></> : <span className="tag gold">{t("fleet.noTruck")}</span>}</td>
                <td>{orderCell(liveOrder((o) => o.assigned_driver_id === d.id))}</td>
                <td><Status v={d.status} /></td>
                <td className="end">{d.status === "on_duty" && planBtn(d.id)}
                  <RemoveButton label={`${t("fleet.remove")} ${d.name}`} confirmText={t("fleet.confirmDriver", { name: t.d(d.name) })} remove={() => removeDriver(d.id)} onDone={reloadFleet} /></td></tr>
            ), 9)}
        </div>
      )}

      {tab === "trucks" && (
        <div className="card scroll"><Title>{t("trucks.title")}</Title>
          {tools(trucks, t("search.trucks"))}
          {hubBlocks("truck", truckRows, <tr><th>{t("th.truck")}</th><th>{t("th.type")}</th><th>{t("th.capacity")}</th><th>{t("th.status")}</th><th>{t("th.driver")}</th><th>{t("th.route")}</th><th>{t("th.order")}</th><th /></tr>, (x) => {
              const d = driverOf(x.driver_id);
              return (
                <tr key={x.id}><td><b>{x.id}</b><small>{x.registration_number}</small></td><td>{vehicle(x.vehicle_type)}</td>
                  <td>{t("kg", { n: x.Payload.toLocaleString("en-IN") })}</td>
                  <td><Status v={x.status} /></td>
                  <td>{d || x.driver_id ? person(d, x.driver_id) : <span className="tag gold">{t("fleet.noDriver")}</span>}</td>
                  <td>{t.d(x.route_name) || dash}</td>
                  <td>{orderCell(liveOrder((o) => o.assigned_truck_id === x.id))}</td>
                  <td className="end">{d && planBtn(d.id)}
                    <RemoveButton label={`${t("fleet.remove")} ${x.registration_number}`} confirmText={t("fleet.confirmTruck", { name: x.registration_number })} remove={() => removeTruck(x.id)} onDone={reloadFleet} /></td></tr>
              );
            }, 8)}
        </div>
      )}

      {tab === "trips" && (
        <div className="card scroll trips"><Title>{t("trips.title")}</Title>
          {tools(realTrips, t("search.trips"))}
          <table>
            <thead><tr><th>{t("th.trip")}</th><th>{t("th.driver")}</th><th>{t("th.truck")}</th><th>{t("th.fromTo")}</th><th>{t("th.route")}</th><th>{t("th.status")}</th><th>{t("th.parcels")}</th><th>{t("th.estTime")}</th><th>{t("th.estFuel")}</th><th>{t("th.estCo2")}</th></tr></thead>
            <tbody>{tripRows.length ? tripRows.map((x) => (
              <tr key={x.id}><td><b>{x.id}</b></td>
                <td>{person(driverOf(x.driver_id), x.driver_id)}</td>
                <td><b>{x.truck_id}</b><small>{truckOf(x.truck_id)?.registration_number}</small></td>
                <td>{t.d(x.source)}<small>→ {t.d(x.destination)}</small></td>
                <td>{t.d(x.route_name)}<small><Region v={regionOf(x)} /></small></td>
                <td><Status v={x.status} /></td>
                <td>{parcels(x)}</td>
                <TripEstimate trip={x} truck={truckOf(x.truck_id)} pref={plans[x.driver_id] ?? "fastest"} /></tr>
            )) : noRows(10)}</tbody>
          </table>
          <p className="api-note"><Info size={14} />{t("trips.est")}</p>
        </div>
      )}

    </main>
  );
}

// Time, fuel and CO₂ for a trip on its assigned option, from the same road calculations as the planner and the
// driver's screen; the backend's stored estimate only while roads load or when the trip's places can't be mapped.
function TripEstimate({ trip, truck, pref }) {
  const t = useT();
  const routes = useRoutes(trip, truck), o = routes?.options?.[pref];
  const show = (v, unit) => (v == null ? <span className="dash">—</span> : t(unit, { n: unit === "min" ? Math.round(v) : Math.round(v * 10) / 10 }));
  if (!o) {
    return (<>
      <td>{show(trip.estimated_travel_time_minutes, "min")}</td>
      <td>{show(trip.estimated_fuel_consumption_liters, "lit")}</td>
      <td>{show(trip.estimated_co2_emissions_kg, "kg")}</td>
    </>);
  }
  return (<>
    <td>{show(o.min, "min")}<small>{t(`pref.${pref}`)}</small></td>
    <td>{show(o.fuel, "lit")}</td>
    <td>{show(o.co2, "kg")}</td>
  </>);
}
