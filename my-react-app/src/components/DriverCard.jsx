import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { getDriverProfile } from "../api";
import { Status } from "./ui";
import { useT } from "../i18n";

// Driver profile card. Real: delivered orders, customers, hubs, dates, planned route km. Estimated: on-time share,
// time taken (created to delivered) and CO₂ (same diesel rates as the planner); the card says so.
const dur = (m) => (m >= 120 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`);
const day = (iso) => new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
const initials = (name) => name.split(" ").map((w) => w[0]).join("");

export default function DriverCard({ driverId, hubNames, truck, onClose }) {
  const t = useT();
  const [p, setP] = useState(null);
  const [err, setErr] = useState("");
  const close = useRef(onClose);
  useEffect(() => { close.current = onClose; });
  useEffect(() => {
    let live = true;
    getDriverProfile(driverId).then((x) => live && setP(x), (e) => live && setErr(e.message));
    const esc = (e) => e.key === "Escape" && close.current();
    window.addEventListener("keydown", esc);
    return () => { live = false; window.removeEventListener("keydown", esc); };
  }, [driverId]);

  const max = p ? Math.max(p.this_month_deliveries, p.last_month_deliveries, 1) : 1;
  const change = p && p.last_month_deliveries
    ? Math.round(((p.this_month_deliveries - p.last_month_deliveries) / p.last_month_deliveries) * 100) : null;
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="card dc" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        <button className="icon-btn dc-close" onClick={onClose} aria-label={t("fleet.cancel")}><X size={18} /></button>
        {err && <p className="form-err">{err}</p>}
        {!p && !err && <p>{t("loading")}</p>}
        {p && (<>
          <div className="dc-head">
            <span className="avatar">{initials(t.d(p.name))}</span>
            <div>
              <h2>{t.d(p.name)}</h2>
              <small>{[p.driver_id, t.d(hubNames[p.home_hub_id]), truck && `${truck.id} · ${truck.registration_number}`].filter(Boolean).join(" · ")}</small>
              {p.best_in_hub && <span className="best">★ {t("dc.best")}</span>} <Status v={p.status} />
            </div>
          </div>
          <section className="nums">
            <div className="stat"><span>{t("dc.total")}</span><b>{p.total_deliveries}</b></div>
            <div className="stat"><span>{t("dc.onTime")}</span><b>{p.on_time_percent == null ? "—" : `${p.on_time_percent}%`}</b><small>{t("dc.est")}</small></div>
            <div className="stat"><span>{t("dc.km")}</span><b>{p.total_distance_km.toLocaleString("en-IN")} km</b><small>{t("dc.planned")}</small></div>
            <div className="stat"><span>{t("th.rating")}</span><b>★ {p.rating}</b><small>{t("yrs", { n: p.experience_years })}</small></div>
          </section>
          <div className="two">
            <div>
              <h3>{t("dc.orders")}</h3>
              {p.recent_orders.length ? (
                <table>
                  <thead><tr><th>{t("dc.order")}</th><th>{t("dc.customer")}</th><th>{t("dc.route")}</th><th>{t("dc.date")}</th><th>{t("dc.time")}</th></tr></thead>
                  <tbody>{p.recent_orders.map((o) => (
                    <tr key={o.order_id}><td><b>{o.order_id}</b></td><td>{o.customer_name}</td>
                      <td>{t.d([o.from_hub, o.via_subhub].filter(Boolean).join(" → "))}<small>{o.to_address}</small></td>
                      <td>{day(o.delivered_at)}</td><td>{dur(o.minutes_taken)}</td></tr>
                  ))}</tbody>
                </table>
              ) : <p className="empty-row">{t("dc.none")}</p>}
              {p.total_deliveries > p.recent_orders.length && <p className="dc-note">{t("dc.showing", { a: p.recent_orders.length, b: p.total_deliveries })}</p>}
            </div>
            <div>
              <h3>{t("dc.months")}</h3>
              <div className="chart">
                <div><span>{p.last_month_deliveries}</span><i style={{ height: `${(p.last_month_deliveries / max) * 100}%`, background: "var(--mute)", opacity: 0.45 }} /></div>
                <div><span>{p.this_month_deliveries}</span><i style={{ height: `${(p.this_month_deliveries / max) * 100}%`, background: "var(--saffron)" }} /></div>
              </div>
              <div className="lbl"><span>{p.last_month_label}</span><span>{p.this_month_label}</span></div>
              {change != null && <small className="dc-note">{change >= 0 ? "+" : ""}{change}%</small>}
              <div className="co2"><small>{t("dc.co2")}</small><b>{p.co2_this_month_kg} kg</b><small>{t("dc.co2note", { n: p.co2_total_kg })}</small></div>
            </div>
          </div>
          <p className="dc-note">{t("dc.method")}</p>
        </>)}
      </div>
    </div>
  );
}
