import { useState } from "react";
import { Check, CheckCheck, Clock, Fuel, Leaf, MessageSquare, Navigation, Package, Route, Ruler, Send, Star } from "lucide-react";
import { PREFS, option, recReasonKey, recommendedPref, useRoutes } from "../hooks";
import DeliveryView from "./DeliveryView";
import { currentOrder } from "../orderRoute";
import RouteMap from "./RouteMap";
import { Status, Region } from "./ui";
import { regionOf } from "../data/places";
import { useT, noteText, noteTime } from "../i18n";

const STOPS = [0, 50, 100];
const TABS = [["route", Route], ["delivery", Navigation], ["message", MessageSquare], ["deliveries", Package]];

// Route planning for one driver, shown beside the fleet table on the overview.
// `trip` and `truck` come from the backend and may be missing (an off-duty driver has neither).
export default function PlannerPanel({ driver: wd, truck: wt, trip, plan, driverChoice, assignPlan, notes, sendNote, orders = [] }) {
  const t = useT();
  const name = t.d(wd.name), first = name.split(" ")[0];
  const [tab, setTab] = useState("route");
  const [bal, setBal] = useState(STOPS[Math.max(PREFS.indexOf(driverChoice ?? plan), 0)]);
  const [msg, setMsg] = useState("");
  // The slider follows the driver's own pick when it arrives or changes (adjust-during-render, not an effect).
  const [prevChoice, setPrevChoice] = useState(driverChoice);
  if (driverChoice !== prevChoice) {
    setPrevChoice(driverChoice);
    if (driverChoice) setBal(STOPS[Math.max(PREFS.indexOf(driverChoice), 0)]);
  }
  const routes = useRoutes(trip, wt), data = routes?.options ? routes : null;
  const orderLoading = !!trip?.tracking_code?.startsWith("ORD-") && !trip.order; // the order list is still being fetched
  const orderRef = trip?.order?.order_id ?? (trip ? t.d(trip.route_name).split(":")[0] : "");
  const rec = recommendedPref(), recReason = recReasonKey(trip?.order?.priority);

  const pref = PREFS[bal < 34 ? 0 : bal < 67 ? 1 : 2];
  const pick = data && option(data, pref), base = data && option(data, PREFS[0]);
  const sameRoad = pick && base && pick.line === base.line;
  const dMin = pick && pick.min - base.min, dCo2 = pick && +(pick.co2 - base.co2).toFixed(base.co2 < 10 ? 2 : 1);
  const dFuel = pick && +(pick.fuel - base.fuel).toFixed(base.fuel < 10 ? 2 : 1), dKm = pick && +(pick.km - base.km).toFixed(1);
  const choiceOpt = data && driverChoice ? option(data, driverChoice) : null;
  const choiceMore = choiceOpt && base && {
    m: choiceOpt.min - base.min,
    f: +(choiceOpt.fuel - base.fuel).toFixed(base.fuel < 10 ? 2 : 1),
    c: +(choiceOpt.co2 - base.co2).toFixed(base.co2 < 10 ? 2 : 1),
  };
  const mine = notes.filter((n) => n.driver_id === wd.id);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const run = (job) => { setBusy(true); setFailed(false); job().then(() => setBusy(false), () => { setBusy(false); setFailed(true); }); };
  const assign = () => run(() => assignPlan(wd.id, pref));
  const send = () => run(() => sendNote(wd.id, msg.trim()).then(() => setMsg("")));
  const progress = trip && trip.parcels_total ? trip.parcels_delivered / trip.parcels_total : 0;

  return (
    <aside className="card planner" aria-labelledby="plan-h">
      <header className="planner-head">
        <div className="planner-who">
          <span className="avatar">{name.split(" ").map((w) => w[0]).join("")}</span>
          <div>
            <small>{t("plan.title")}</small>
            <h2 id="plan-h">{name}</h2>
            <span className="meta">{wt ? `${wt.id} · ${wt.registration_number} · ` : ""}<Star size={12} className="star" fill="currentColor" />{wd.rating}</span>
          </div>
        </div>
        {trip && <Status v={trip.status} />}
      </header>

      {driverChoice && driverChoice !== rec && !choiceOpt && (
        <p className="driver-chose" role="status" style={{ margin: "8px 16px" }}>{t("plan.notice", { name: first, r: t(`pref.${driverChoice}`), o: orderRef })}</p>
      )}

      <nav className="seg">{TABS.map(([k, Icon]) => (
        <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>
          <Icon size={15} />{t(`ptab.${k}`)}{k === "message" && mine.length > 0 && <span className="count">{mine.length}</span>}
        </button>
      ))}</nav>

      <div className="planner-body">
        {tab === "delivery" && (
          <DeliveryView bare order={currentOrder(orders.filter((o) => o.assigned_driver_id === wd.id))} />
        )}
        {tab === "route" && (!trip || !wt ? <p className="empty">{t("noTrip", { name })}</p> : (<>
          <p className="current"><small>{t("who.current")}</small><b>{t.d(trip.route_name)}</b><Region v={regionOf(trip)} /><span>{t.d(trip.source)} → {t.d(trip.destination)}</span></p>
          <div className="ends"><span>{t("ends.fast")}</span><span>{t("ends.green")}</span></div>
          <input type="range" min="0" max="100" value={bal} onChange={(e) => setBal(+e.target.value)} aria-label={`${t("ends.fast")} – ${t("ends.green")}`} />
          <div className="chips">{PREFS.map((p, i) => <button key={p} className={pref === p ? "on" : ""} onClick={() => setBal(STOPS[i])}>{t(`pref.${p}`)}{p === rec && <span className="rec-star" title={t(recReason)}> ★</span>}</button>)}</div>
          <p className="rec-note"><b>{t("rec.tag")}: {t(`pref.${rec}`)}</b> · {t(recReason)}</p>
          {driverChoice && choiceOpt && (
            <p className="driver-chose">
              {driverChoice !== rec ? t("plan.notice", { name, r: t(`pref.${driverChoice}`), o: orderRef }) : t("plan.driverChose", { name, r: t(`pref.${driverChoice}`) })}
              {driverChoice !== rec && choiceMore && (choiceMore.m > 0 || choiceMore.c > 0) && <> ({t("plan.driverChoseMore", choiceMore)})</>}
            </p>
          )}
          {pick && <h3 className="ask">{pick.pref === base.pref ? t("ask.base") : sameRoad ? t("opt.same") : (dMin <= 0 && dFuel <= 0 && dCo2 <= 0 ? t("ask.less", { c: -dCo2, f: -dFuel, m: -dMin }) : t("ask.save", { c: dCo2, f: dFuel, m: dMin }))}</h3>}
          <RouteMap trip={trip} truck={wt} pref={pref} progress={progress} showAll big banner={<span className="tag">{t.d(trip.source)} → {t.d(trip.destination)} · {t("ofDelivered", { d: trip.parcels_delivered, n: trip.parcels_total })}</span>} />
          {pick && <p className="opt-note"><b>{t("opt.mark")}</b> {sameRoad && pick.pref !== base.pref ? t("opt.same") : pick.pref === base.pref ? t("opt.fastest") : t("opt.saves", { n: t(`pref.${pick.pref}`), c: dCo2, f: dFuel, m: dMin })}</p>}
          {!data && <p className="empty">{t(routes || orderLoading ? "map.via.loading" : "map.unknown")}</p>}
          {pick && (<>
            <div className="metrics four">
              <div><small><Clock size={13} />{t("m.time")}</small><b>{t("min", { n: pick.min })}</b><span>{dMin ? t("plusMin", { n: dMin }) : t("tag.time")}</span></div>
              <div><small><Leaf size={13} />{t("m.co2")}</small><b>{t("kg", { n: pick.co2 })}</b><span>{dCo2 ? `+${dCo2}` : t("tag.co2")}</span></div>
              <div><small><Fuel size={13} />{t("why.fuel")}</small><b>{t("lit", { n: pick.fuel })}</b><span>{dFuel ? `+${dFuel}` : t("tag.fuel")}</span></div>
              <div><small><Ruler size={13} />{t("why.dist")}</small><b>{t("km", { n: pick.km })}</b><span>{dKm ? t("moreKm", { n: dKm }) : t("baseline")}</span></div>
            </div>
          </>)}
        </>))}

        {tab === "message" && (<>
          <label className="lbl" htmlFor="instr">{t("instr", { name })}</label>
          <textarea id="instr" rows="3" value={msg} onChange={(e) => setMsg(e.target.value)} placeholder={t("msg.ph")} />
          <button className="btn" disabled={!msg.trim() || busy} onClick={send}><Send size={15} />{t("send")}</button>
          {failed && <p className="auth-error">{t("msg.failed")}</p>}
          <h4 className="sub-h">{t("sent")}</h4>
          {mine.length
            ? <ul className="log">{mine.map((n) => (
              <li key={n.id}><small>{noteTime(n)}<span className={`seen ${n.read ? "on" : ""}`}>{n.read ? <CheckCheck size={14} /> : <Check size={14} />}{t(n.read ? "msg.read" : "msg.sent")}</span></small>{noteText(n, t, name)}</li>
            ))}</ul>
            : <p className="empty">{t("noMsgs")}</p>}
        </>)}

        {tab === "deliveries" && (trip ? (<>
          <h4 className="sub-h first">{t.d(trip.source)} → {t.d(trip.destination)}</h4>
          <p>{t("ofDelivered", { d: trip.parcels_delivered, n: trip.parcels_total })}</p>
          <div className="bar big"><i style={{ width: `${progress * 100}%` }} /></div>
        </>) : <p className="empty">{t("noTrip", { name })}</p>)}
      </div>

      {tab === "route" && pick && (
        <footer className="planner-foot">
          {failed && tab === "route" && <p className="auth-error">{t("msg.failed")}</p>}
          <button className="btn block" disabled={plan === pref || busy} onClick={assign}>
            {plan === pref ? t("assigned", { name: first }) : t("assign", { name })}
          </button>
        </footer>
      )}
    </aside>
  );
}
