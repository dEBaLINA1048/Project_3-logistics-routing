import { useEffect, useState } from "react";
import { Clock, MapPin, Navigation, Phone, Ruler, Warehouse } from "lucide-react";
import OrderMap from "./OrderMap";
import { Title } from "./ui";
import { getOrderDirections } from "../api";
import { useT } from "../i18n";
import { googleMapsUrl } from "../orderRoute";

function Steps({ orderId }) {
  const t = useT();
  const [state, setState] = useState({ id: null, steps: null });
  useEffect(() => {
    const c = new AbortController();
    getOrderDirections(orderId, c.signal).then(
      (r) => setState({ id: orderId, steps: r.available ? r.steps : [] }),
      (e) => e.name !== "AbortError" && setState({ id: orderId, steps: [] }),
    );
    return () => c.abort();
  }, [orderId]);
  if (state.id !== orderId) return <p className="steps-note">{t("dv.stepsLoading")}</p>;
  if (!state.steps.length) return <p className="steps-note">{t("dv.stepsNone")}</p>;
  return (
    <ol className="steps" aria-label={t("dv.steps")}>
      {state.steps.map((s, i) => (
        <li key={i}><span>{t.d(s.instruction)}</span><small>{s.distance_m >= 1000 ? t("km", { n: (s.distance_m / 1000).toFixed(1) }) : t("dv.metres", { n: s.distance_m })}</small></li>
      ))}
    </ol>
  );
}

// "Current delivery": the map with the route and direction arrows, who to deliver to, how far, and live navigation.
// Used on the driver's own screen and in the control room's driver card.
export default function DeliveryView({ order, bare = false }) {
  const t = useT();
  const body = !order ? <p className="empty">{t("dv.none")}</p> : (
    <div className="delivery-grid">
      <OrderMap order={order} hubs={[]} />
      <div className="delivery-info">
        <div className="delivery-cust">
          <small>{t("dv.order", { id: order.order_id })}</small>
          <b>{order.customer_name}</b>
          <span><MapPin size={13} /> {t.d(order.customer_address)}</span>
          <span><Phone size={13} /> <a href={`tel:${order.mobile_number}`}>{order.mobile_number}</a></span>
          <span><Warehouse size={13} /> {t.d([order.mother_hub_name, order.subhub_name].filter(Boolean).join(" → "))}</span>
        </div>
        <div className="delivery-nums">
          <span><Ruler size={14} />{t("km", { n: order.route_distance_km.toFixed(1) })}</span>
          <span><Clock size={14} />{t("min", { n: Math.round(order.estimated_travel_time_minutes) })}</span>
        </div>
        <a className="btn gmaps-btn" href={googleMapsUrl(order)} target="_blank" rel="noopener noreferrer"><Navigation size={16} />{t("dv.gmaps")}</a>
        <small className="steps-note">{t("dv.gmapsHint")}</small>
        <Steps orderId={order.order_id} />
      </div>
    </div>
  );
  return bare ? <div className="delivery">{body}</div> : <div className="card delivery"><Title>{t("dv.title")}</Title>{body}</div>;
}
