import { useEffect, useId, useRef, useState } from "react";
import { CircleCheck, Clock, IndianRupee, LoaderCircle, LocateFixed, Map as MapIcon, MapPin, PackagePlus, Phone, Route, Truck, User, Warehouse, X } from "lucide-react";
import OrderMap from "./OrderMap";
import TableTools from "./TableTools";
import { Title } from "./ui";
import { suggestAddresses, reverseAddress, getFacilities, quoteOrder } from "../api";
import { recommendedPref } from "../hooks";
import { useT } from "../i18n";

// "Priority" is sent to the backend as URGENT (direct from the mother hub, no sub-hub).
const PRIORITIES = ["NORMAL", "URGENT"];
// The control room does not track "in transit": an order is Assigned until it is Delivered (or Cancelled).
const displayStatus = (o) => (o.order_status === "IN_TRANSIT" ? "ASSIGNED" : o.order_status);
const STATUSES = ["ASSIGNED", "DELIVERED", "CANCELLED"];
const TONE = { ASSIGNED: "gold", IN_TRANSIT: "", DELIVERED: "green", CANCELLED: "red" };
const NEXT = { ASSIGNED: ["DELIVERED", "ord.deliver"] }; // the driver starts deliveries; the control room only watches
const digits = (s) => s.replace(/\D/g, "");
const matches = (q, ...fields) => !q || fields.some((f) => f && String(f).toLowerCase().includes(q));
const time = (iso) => new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

// The customer section: enter name, phone and address, press Generate, and the backend creates the order
// (its id, the assigned driver and truck, and the road route). Each order then appears as a card below.
export default function OrdersPanel({ orders, place, setStatus, plan, driverChoices = {} }) {
  const t = useT();
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [address, setAddress] = useState(null); // a catalogue result or free-form address
  const [priority, setPriority] = useState("NORMAL");
  const [landmark, setLandmark] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [addressDraft, setAddressDraft] = useState("");
  const [suggest, setSuggest] = useState(NO_SUGGEST);
  const [shown, setShown] = useState(null); // order id drawn on the map
  const [pinning, setPinning] = useState(false); // a map click is being looked up
  const [pinMode, setPinMode] = useState(false); // the customer was asked to tap their exact spot
  const [hubs, setHubs] = useState([]); // mother hubs, marked on the map for orientation
  const mapWrapRef = useRef(null);
  useEffect(() => {
    getFacilities().then((f) => setHubs(f.filter((x) => x.tier === 1 && Number.isFinite(x.latitude))), () => {});
  }, []);
  const [quote, setQuote] = useState(null); // backend price preview for the form
  const [quoteBusy, setQuoteBusy] = useState(false);
  const quoteCtl = useRef(null);
  const [fresh, setFresh] = useState(null); // order id just created, highlighted
  const [query, setQuery] = useState("");
  // Once the delivery location is known (a suggestion, a catalogue address, or a map pin), ask the
  // backend what the order would cost; changing the priority re-quotes since the route changes.
  useEffect(() => {
    quoteCtl.current?.abort();
    if (!address) return undefined;
    const c = (quoteCtl.current = new AbortController());
    const timer = setTimeout(() => {
      setQuoteBusy(true);
      quoteOrder({ address, priority, landmark, signal: c.signal }).then(
        (q) => { setQuote(q); setQuoteBusy(false); },
        (e) => { if (e.name !== "AbortError") { setQuote(null); setQuoteBusy(false); } },
      );
    }, 350);
    return () => { clearTimeout(timer); c.abort(); };
  }, [address, priority, landmark]);
  const [only, setOnly] = useState("all");
  const [formKey, setFormKey] = useState(0); // bumped after each order so the address box starts empty

  const phoneOk = digits(phone).length === 10;
  const ready = name.trim() && phoneOk && address && !busy;
  const typing = !address && suggest.list.length > 0; // suggestions take over the map while typing (even once the dropdown closes)
  const mapOrder = typing ? null : orders.find((o) => o.order_id === shown);
  // The order's map shows one route: the recommended one until its driver picks his own, then his pick.
  const mapPref = mapOrder ? (driverChoices[mapOrder.assigned_driver_id] ?? recommendedPref()) : null;
  // While an order's route is on the map, clicks belong to the map (pan/zoom), not to pinning.
  const canPinOnMap = !mapOrder && !pinning;

  // A click on the map drops (or moves) the pin, and the backend fills the address box
  // with the nearest place OpenStreetMap knows there (reverse geocoding). Without a
  // reachable lookup service the typed address is kept with the pinned coordinates.
  const pinAddressOnMap = ({ latitude, longitude }) => {
    setPinning(true); setError(null);
    reverseAddress(latitude, longitude).then((a) => {
      setAddress(a); setAddressDraft(a.full_address);
      setSuggest(NO_SUGGEST); setShown(null);
    }, (err) => {
      const full_address = (address?.full_address || addressDraft).trim();
      if ((err.status === 503 || err.message === "offline") && full_address.length >= 3) {
        setAddress({ id: null, source: "map_pin", name: full_address, full_address, latitude, longitude });
        setSuggest(NO_SUGGEST); setShown(null);
      } else {
        setError(err.message === "offline" ? t("load.offline") : err.message);
      }
    }).finally(() => { setPinning(false); setPinMode(false); });
  };

  // "Pin my location on the map" closes the list and brings the map into view so the
  // customer can tap the exact spot (useful for villages the search cannot find).
  const startPinMode = () => {
    setSuggest((x) => ({ ...x, open: false }));
    setPinMode(true);
    mapWrapRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  const submit = (e) => {
    e.preventDefault();
    if (!ready) return;
    setBusy(true); setError(null);
    place({ customer_name: name.trim(), mobile_number: digits(phone), address, priority, landmark }).then((o) => {
      setFresh(o.order_id); setShown(o.order_id); setAddressDraft("");
      setName(""); setPhone(""); setAddress(null); setLandmark(""); setPriority("NORMAL"); setFormKey((k) => k + 1); setSuggest(NO_SUGGEST); setQuote(null);
    }, (err) => setError(err.message === "offline" ? t("load.offline") : err.message)).finally(() => setBusy(false));
  };

  const q = query.trim().toLowerCase();
  const list = orders.filter((o) => (only === "all" || displayStatus(o) === only)
    && matches(q, o.order_id, o.customer_name, o.mobile_number, o.customer_address, o.assigned_driver_name, o.assigned_driver_id, o.assigned_truck_registration_number));

  return (<div className="orders-tab">
    <div className="card">
      <Title>{t("ord.newTitle")}</Title>
      <div className="order-new">
        <form className="order-form" onSubmit={submit} noValidate>
          <label className="field"><span>{t("ord.name")}</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("auth.namePh")} maxLength={120} autoComplete="off" required />
          </label>
          <label className="field"><span>{t("ord.phone")}</span>
            <input value={phone} onChange={(e) => setPhone(e.target.value)} inputMode="tel" placeholder={t("auth.phonePh")} maxLength={14} autoComplete="off" required aria-invalid={phone && !phoneOk ? true : undefined} />
            {phone && !phoneOk && <small className="err">{t("ord.badPhone")}</small>}
          </label>
          <AddressBox key={formKey} value={address} onPick={(a) => { setAddress(a); setQuote(null); setShown(null); }} onDraftChange={setAddressDraft} onPinMode={startPinMode} {...{ suggest, setSuggest }} />
          <label className="field"><span>{t("ord.landmark")}</span>
            <input value={landmark} onChange={(e) => setLandmark(e.target.value)} placeholder={t("ord.landmarkPh")} maxLength={200} autoComplete="off" />
          </label>
          <div className="field"><span>{t("ord.priority")}</span>
            <div className="chips filter" role="radiogroup" aria-label={t("ord.priority")}>
              {PRIORITIES.map((p) => <button key={p} type="button" role="radio" aria-checked={priority === p} className={priority === p ? "on" : ""} onClick={() => setPriority(p)}>{t(`prio.${p}`)}</button>)}
            </div>
          </div>
          {quote && !quoteBusy ? (
            <div className="price-box" aria-live="polite">
              <div className="price-row"><span>{t("ord.delivery")}</span><b>{t("rs", { n: Math.round(quote.delivery_charge) })}</b></div>
              {quote.priority_fee > 0 && (
                <div className="price-row"><span>{t("ord.prioFee", { p: quote.delivery_charge ? Math.round((quote.priority_fee / quote.delivery_charge) * 100) : 0 })}</span><b>{t("rs", { n: Math.round(quote.priority_fee) })}</b></div>
              )}
              <div className="price-row total"><span>{t("ord.total")}</span><b>{t("rs", { n: Math.round(quote.total_charge) })}</b></div>
              <small>{t("km", { n: quote.route_distance_km.toFixed(1) })}</small>
            </div>
          ) : quoteBusy ? (
            <div className="price-box"><small className="api-note"><LoaderCircle size={13} className="spin" />{t("ord.quoting")}</small></div>
          ) : null}
          <button className="btn block" disabled={!ready}>
            {busy ? <><LoaderCircle size={16} className="spin" />{t("ord.generating")}</> : <><PackagePlus size={16} />{t("ord.generate")}</>}
          </button>
          {error && <p className="api-note" role="alert">{error}</p>}
        </form>
        <OrderMap suggestions={typing ? suggest.list : []} active={suggest.active} picked={address} order={mapOrder} pref={mapPref} locating={pinning} pinMode={pinMode && canPinOnMap} wrapRef={mapWrapRef} hubs={hubs}
          onPick={(a) => { setAddress(a); setQuote(null); setShown(null); setSuggest(NO_SUGGEST); }}
          onSelectLocation={canPinOnMap ? pinAddressOnMap : undefined} />
      </div>
    </div>

    <div className="card">
      <Title right={<span className="tag gold">{t("ord.count", { n: orders.length })}</span>}>{t("ord.madeTitle")}</Title>
      <TableTools {...{ query, setQuery, placeholder: t("search.orders"), value: only, setValue: setOnly }}
        filters={[["all", t("all"), orders.length], ...STATUSES.map((k) => [k, t(`ost.${k}`), orders.filter((o) => displayStatus(o) === k).length])]} />
      {list.length ? (
        <div className="order-cards">{list.map((o) => (
          <OrderCard key={o.order_id} o={o} fresh={o.order_id === fresh} onMap={o.order_id === shown}
            show={() => { setShown(o.order_id); setSuggest((x) => ({ ...x, list: [] })); window.scrollTo({ top: 0, behavior: "smooth" }); }} setStatus={setStatus} plan={plan} />
        ))}</div>
      ) : <p className="empty">{orders.length ? t("noMatch") : t("ord.noneMade")}</p>}
    </div>
  </div>);
}

// Catalogue suggestions remain convenient, but a free-form address can also be geocoded on submission.
// The suggestion list lives in the parent so the map can show the same addresses.
const NO_SUGGEST = { list: [], active: -1, open: false, state: "idle", error: "" }; // state: idle | loading | done | error

function AddressBox({ value, onPick, onDraftChange, onPinMode, suggest, setSuggest }) {
  const t = useT();
  const id = useId();
  const [text, setText] = useState("");
  const timer = useRef(null);
  const ctl = useRef(null);
  const { list, active, open, state, error } = suggest;
  useEffect(() => () => { clearTimeout(timer.current); ctl.current?.abort(); }, []);

  // Search after a pause in typing; a newer keystroke cancels the older request.
  const lookup = (raw) => {
    const q = raw.trim();
    clearTimeout(timer.current); ctl.current?.abort();
    if (!q) { setSuggest({ ...NO_SUGGEST, open: true }); return; }
    setSuggest((x) => ({ ...x, open: true, state: "loading", error: "" }));
    const c = (ctl.current = new AbortController());
    timer.current = setTimeout(() => suggestAddresses(q, c.signal).then(
      (r) => setSuggest((x) => ({ ...x, list: r, active: r.length ? 0 : -1, state: "done", error: "" })),
      (e) => e.name !== "AbortError" && setSuggest((x) => ({ ...x, list: [], active: -1, state: "error", error: e.message })),
    ), 400);
  };
  const pick = (a) => {
    onPick(a);
    setText(a.full_address);
    onDraftChange(a.full_address);
    setSuggest(NO_SUGGEST);
  };
  const selectTypedAddress = () => {
    const full_address = text.trim();
    if (!full_address) return;
    pick({ id: null, name: full_address, full_address, latitude: null, longitude: null });
  };
  const onKey = (e) => {
    if (!open) return;
    if (e.key === "Enter" && !list.length && text.trim().length >= 3 && (state === "done" || state === "error")) {
      e.preventDefault();
      selectTypedAddress();
      return;
    }
    if (!list.length) return;
    if (e.key === "ArrowDown") { e.preventDefault(); setSuggest((x) => ({ ...x, active: (x.active + 1) % list.length })); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setSuggest((x) => ({ ...x, active: (x.active - 1 + list.length) % list.length })); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); pick(list[active]); }
    else if (e.key === "Escape") setSuggest((x) => ({ ...x, open: false }));
  };
  const shown = value ? value.full_address : text;
  const hl = (name) => {
    const q = text.trim(), i = q ? name.toLowerCase().indexOf(q.toLowerCase()) : -1;
    return i < 0 ? t.d(name) : <>{name.slice(0, i)}<mark>{name.slice(i, i + q.length)}</mark>{name.slice(i + q.length)}</>;
  };

  return (
    <div className="field addr">
      <span id={`${id}-l`}>{t("ord.address")}</span>
      <div className="addr-box">
        <MapPin size={16} aria-hidden="true" />
        <input role="combobox" aria-labelledby={`${id}-l`} aria-expanded={open && list.length > 0} aria-controls={`${id}-list`} aria-autocomplete="list"
          aria-activedescendant={open && active >= 0 ? `${id}-${active}` : undefined}
          value={shown} placeholder={t("ord.addressPh")} autoComplete="off"
          onChange={(e) => { if (value) onPick(null); setText(e.target.value); onDraftChange(e.target.value); lookup(e.target.value); }}
          onFocus={() => !value && text.trim() && setSuggest((x) => ({ ...x, open: true }))}
          onBlur={() => setTimeout(() => setSuggest((x) => ({ ...x, open: false })), 150)} onKeyDown={onKey} />
        {state === "loading" && <LoaderCircle size={15} className="spin" aria-hidden="true" />}
        {shown && <button type="button" className="icon-btn sm" aria-label={t("clear")} onClick={() => { onPick(null); setText(""); onDraftChange(""); lookup(""); }}><X size={14} /></button>}
      </div>
      {open && !value && text.trim() && (
        <ul className="addr-list" id={`${id}-list`} role="listbox">
          {list.map((a, i) => (
            <li key={a.id ?? a.full_address} id={`${id}-${i}`} role="option" aria-selected={i === active} className={i === active ? "on" : ""}
              onMouseDown={(e) => { e.preventDefault(); pick(a); }} onMouseEnter={() => setSuggest((x) => ({ ...x, active: i }))}>
              <span className="addr-no">{i + 1}</span>
              <span><b>{hl(a.name)}</b><small>{t.d(a.full_address)}</small></span>
            </li>
          ))}
          {list.some((a) => a.source === "openstreetmap") && <li className="osm-attribution" translate="no">© OpenStreetMap contributors · Photon</li>}
          <li className="addr-none">
            <button type="button" className="addr-use" onMouseDown={(e) => e.preventDefault()} onClick={onPinMode}>
              <LocateFixed size={14} />{t("ord.pinOnMap")}
            </button>
          </li>
          {(state === "done" || state === "error") && text.trim().length >= 3 && <li className="addr-none">
            <button type="button" className="addr-use" onMouseDown={(e) => e.preventDefault()} onClick={selectTypedAddress}>
              <MapPin size={14} />{t("ord.useTyped", { q: text.trim() })}
            </button>
          </li>}
          {state === "error" && <li className="addr-none">{error || t("ord.searchUnavailable")}</li>}
        </ul>
      )}
      {value && Number.isFinite(value.latitude) && Number.isFinite(value.longitude)
        ? <small className="ok"><CircleCheck size={12} />{value.source === "map_pin" ? t("ord.pinHint") : [value.locality, value.district, value.pincode].filter(Boolean).map(t.d).join(" · ") || t("ord.geocodeHint")}</small>
        : value ? <small className="ok"><CircleCheck size={12} />{t("ord.geocodeHint")}</small>
        : text.trim() && <small>{t("ord.pickHint")}</small>}
    </div>
  );
}

function OrderCard({ o, fresh, onMap, show, setStatus, plan }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  // Starting an order gives the driver a trip for it; the control room is then taken to that driver's plan.
  const change = (status) => {
    setBusy(true); setFailed(false);
    setStatus(o.order_id, status).then(() => status === "IN_TRANSIT" && plan?.(o.assigned_driver_id), () => setFailed(true)).finally(() => setBusy(false));
  };
  const st = displayStatus(o);
  const next = NEXT[st];
  return (
    <article className={`order-card ${fresh ? "fresh" : ""} ${onMap ? "on-map" : ""}`}>
      {fresh && <p className="order-ok"><CircleCheck size={16} />{t("ord.done")}</p>}
      <div className="order-id"><b>{o.order_id}</b><span className={`tag ${TONE[st] ?? ""}`}>{t(`ost.${st}`)}</span></div>
      <small>{time(o.created_at)} · {t(`prio.${o.priority}`)}</small>
      <ul className="order-info">
        <li><User size={13} /><b>{o.customer_name}</b></li>
        <li><Phone size={13} />{o.mobile_number}</li>
        <li><MapPin size={13} />{t.d(o.customer_address)}</li>
      </ul>
      <div className="order-driver">
        <span className="avatar">{(o.assigned_driver_name ?? "?").split(" ").map((w) => w[0]).join("").slice(0, 2)}</span>
        <div><small>{t("ord.driver")}</small><b>{t.d(o.assigned_driver_name) ?? "—"}</b><small>{o.assigned_driver_id}</small></div>
        <div><small>{t("ord.truck")}</small><b><Truck size={13} /> {o.assigned_truck_registration_number ?? "—"}</b><small>{o.assigned_truck_vehicle_type?.replace(/_/g, " ")}</small></div>
      </div>
      <ul className="order-info">
        <li><Warehouse size={13} />{t.d([o.mother_hub_name, o.subhub_name].filter(Boolean).join(" → "))}</li>
        <li><Clock size={13} />{t("km", { n: o.route_distance_km.toFixed(1) })} · {t("min", { n: Math.round(o.estimated_travel_time_minutes) })}</li>
        {o.total_charge > 0 && (
          <li><IndianRupee size={13} /><span><b>{t("rs", { n: Math.round(o.total_charge) })}</b>{" · "}{t("ord.delivery")} {t("rs", { n: Math.round(o.delivery_charge) })}{o.priority_fee > 0 ? ` + ${t("ord.prioFee", { p: o.delivery_charge ? Math.round((o.priority_fee / o.delivery_charge) * 100) : 0 })} ${t("rs", { n: Math.round(o.priority_fee) })}` : ""}</span></li>
        )}
      </ul>
      <div className="order-actions">
        <button type="button" className="ghost-btn" onClick={show} aria-pressed={onMap}><MapIcon size={13} />{t(onMap ? "ord.onMap" : "ord.showMap")}</button>
        {next && <button type="button" className="btn sm" disabled={busy} onClick={() => change(next[0])}>{t(next[1])}</button>}
        {o.order_status === "IN_TRANSIT" && o.trip_id && plan && <button type="button" className="ghost-btn" onClick={() => plan(o.assigned_driver_id)}><Route size={13} />{t("ord.openPlan")}</button>}
        {o.order_status !== "DELIVERED" && o.order_status !== "CANCELLED" && <button type="button" className="ghost-btn danger" disabled={busy} onClick={() => change("CANCELLED")}>{t("ord.cancel")}</button>}
      </div>
      {failed && <small role="alert" className="err">{t("msg.failed")}</small>}
    </article>
  );
}
