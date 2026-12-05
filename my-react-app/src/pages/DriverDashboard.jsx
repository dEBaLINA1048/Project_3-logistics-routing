import { useState } from "react";
import { Check, ChevronDown, CircleCheck, Clock, MapPin, Navigation, Phone, Ruler, Warehouse } from "lucide-react";
import DeliveryView from "../components/DeliveryView";
import { currentOrder } from "../orderRoute";
import RouteMap from "../components/RouteMap";
import RouteOptions from "../components/RouteOptions";
import { Title, Status, Region } from "../components/ui";
import { regionOf } from "../data/places";
import { PREFS, recReasonKey, recommendedPref, useRoutes } from "../hooks";
import { useT } from "../i18n";

const CHECKS = 5; // handover steps, worded in i18n as check.0 … check.4

// Customer orders the backend assigned to this driver (newest first), shown below the trip.
function MyOrders({ orders }) {
  const t = useT();
  return (
    <div className="card"><Title right={<span className="tag gold">{orders.length}</span>}>{t("ord.mine")}</Title>
      {orders.length ? (
        <ul className="my-orders">{orders.map((o) => (
          <li key={o.order_id}>
            <div className="order-id"><b>{o.order_id}</b><span className={`tag ${ORDER_TONE[o.order_status] ?? ""}`}>{t(`ost.${o.order_status}`)}</span></div>
            <b>{o.customer_name}</b>
            <small><MapPin size={12} /> {t.d(o.customer_address)}</small>
            <small><Phone size={12} /> {o.mobile_number}</small>
            <small><Warehouse size={12} /> {t.d([o.mother_hub_name, o.subhub_name].filter(Boolean).join(" → "))} · {t("km", { n: o.route_distance_km.toFixed(1) })} · {t("min", { n: Math.round(o.estimated_travel_time_minutes) })}</small>
          </li>
        ))}</ul>
      ) : <p className="empty">{t("ord.mineNone")}</p>}
    </div>
  );
}
const ORDER_TONE = { ASSIGNED: "gold", IN_TRANSIT: "", DELIVERED: "green", CANCELLED: "red" };

export default function DriverDashboard({ me, truck, trip, plan, choice, choosePlan, deliver, markOrderDelivered, startOrder, orders = [] }) {
  const t = useT();
  const [checks, setChecks] = useState([]); // steps ticked for the parcel being handed over
  const [open, setOpen] = useState(true);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [picking, setPicking] = useState(""); // the option whose pick is being saved
  const road = useRoutes(trip, truck);
  // His own pick when he made one, else the option the control room assigned, else the fastest.
  const effective = choice ?? plan ?? "fastest";
  const route = road?.options?.[effective];
  const rec = recommendedPref();
  const name = t.d(me.name), first = name.split(" ")[0];

  if (!trip) return <main className="wrap driver"><div className="greet"><h1>{t("greet", { name: first })}</h1><p>{t("noTrip", { name })}</p></div><DeliveryView order={currentOrder(orders)} /><div className="cols"><MyOrders orders={orders} /></div></main>;

  const n = trip.parcels_total, done = trip.parcels_delivered, orderTrip = trip.status === "planned" && !!trip.order, live = trip.status === "in_progress" || orderTrip; // an Assigned order shows as a planned trip the driver can already hand over
  // Driving time still ahead: the assigned route's time (else the trip's estimate), scaled by the parcels left.
  const total = route?.min ?? trip.estimated_travel_time_minutes;
  const left = total != null && n ? Math.round(total * (1 - done / n)) : null;
  const toggle = (i) => setChecks((c) => (c.includes(i) ? c.filter((x) => x !== i) : [...c, i]));
  // Each parcel carries an equal share of the CO₂ the driven option saves over the fastest one for the whole trip.
  const pref = effective, opts = road?.options;
  const pick = (p) => {
    if (p === choice) return;
    setPicking(p);
    choosePlan(me.id, p).then(() => setPicking(""), () => setPicking(""));
  };
  const share = opts && n ? Math.max(0, (opts.fastest.co2 - opts[pref].co2) / n) : 0;
  const start = () => {
    setBusy(true); setFailed(false);
    startOrder(trip.order.order_id).then(() => setBusy(false), () => { setBusy(false); setFailed(true); });
  };
  const handOver = () => {
    setBusy(true); setFailed(false);
    (orderTrip ? markOrderDelivered(trip.order.order_id) : deliver(trip.id, pref, +share.toFixed(3))).then(() => { setChecks([]); setBusy(false); }, () => { setBusy(false); setFailed(true); });
  };

  const banner = done < n ? (
    <div className="next-stop">
      <span className="next-ic"><Navigation size={17} /></span>
      <div><small>{t("nextStop", { i: done + 1, n })}</small><b>{t.d(trip.destination)}</b><span>{left != null && live && <><Clock size={12} /> <strong>{t("minAway", { n: left })}</strong> · </>}{t.d(trip.source)} → {t.d(trip.destination)}</span></div>
    </div>
  ) : (
    <div className="next-stop done"><span className="next-ic"><CircleCheck size={17} /></span><div><b>{t("allDone")}</b></div></div>
  );

  const row = (i) => {
    const gone = i < done, next = i === done && live, isOpen = next && open;
    return (
      <li key={i} className={`job ${gone ? "gone" : ""} ${isOpen ? "open" : ""}`}>
        <button className="head" onClick={() => setOpen(!open)} aria-expanded={isOpen} disabled={!next}>
          <span className="no">{gone ? <Check size={15} /> : i + 1}</span>
          <span className="who"><b>{t("parcel", { i: i + 1 })}</b><small>{gone ? t("deliveredLbl") : t.d(trip.destination)}</small></span>
          {next && <ChevronDown size={16} className="chev" />}
        </button>
        {isOpen && (
          <div className="check">
            {[...Array(CHECKS)].map((_, c) => (
              <label key={c}><input type="checkbox" checked={checks.includes(c)} onChange={() => toggle(c)} />{t(`check.${c}`)}</label>
            ))}
            <button className="btn" disabled={busy || checks.length < CHECKS} onClick={handOver}>{t("markDelivered")}</button>
            {failed && <p className="api-note" role="alert">{t("msg.failed")}</p>}
          </div>
        )}
      </li>
    );
  };

  return (
    <main className="wrap driver">
      <div className="greet">
        <h1>{t("greet", { name: first })}</h1>
        <p>{t("truckLine", { plate: truck?.registration_number ?? trip.truck_id, route: t.d(trip.route_name), d: done, n })} <Status v={trip.status} /></p>
        <div className="bar big"><i style={{ width: `${n ? (done / n) * 100 : 0}%` }} /></div>
      </div>

      {orders.length > 0 && <DeliveryView order={currentOrder(orders)} />}

      <div className="cols">
        <div className="card map-card"><Title right={<div className="switch">{PREFS.map((p) => (
          <button key={p} type="button" className={effective === p ? "on" : ""} disabled={picking === p} onClick={() => pick(p)} title={p === rec ? t(recReasonKey(trip?.order?.priority)) : undefined}>{t(`pref.${p}`)}{p === rec && " ★"}</button>
        ))}</div>}>{t("pickRoute")}</Title><RouteMap trip={trip} truck={truck} pref={effective} progress={n ? done / n : 0} showAll big banner={banner} />
          <div className="conds">
            {orderTrip && <button type="button" className="btn sm" disabled={busy} onClick={start}>{t("startTrip")}</button>}
            <span className="rec-note"><b>{t("rec.tag")}: {t(`pref.${rec}`)} ★</b> · {t(recReasonKey(trip?.order?.priority))}</span>
            <span><MapPin size={15} />{t.d(trip.route_name)}</span>
            <Region v={regionOf(trip)} />
            {route && <span><Ruler size={15} />{t("km", { n: route.km })}</span>}
            {total != null && <span><Clock size={15} />{t("min", { n: Math.round(total) })}</span>}
          </div>
        </div>
        <div className="card"><Title>{t("why")}</Title>{truck ? <RouteOptions trip={trip} truck={truck} chosen={effective} /> : <p className="empty">{t("noTrip", { name })}</p>}</div>
      </div>

      <div className="cols">
        <div className="card"><Title>{t("allDel")}</Title>
          <ul className="jobs">{[...Array(n)].map((_, i) => row(i))}</ul>
        </div>
        <MyOrders orders={orders} />
      </div>
    </main>
  );
}
