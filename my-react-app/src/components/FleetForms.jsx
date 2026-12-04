import { useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { addDriver, addTruck } from "../api";
import { useT } from "../i18n";

// Add forms for the Drivers and Trucks tabs. The home hub is required; a driver can be linked to an unassigned
// truck of the same hub (and a truck to an unassigned driver of that hub). The backend re-checks every rule.
const VEHICLES = ["truck", "mini_truck", "van"];

// `hub` locks the form to one Mother Hub (used inside a hub block); without it the hub is chosen in the form.
export function AddFleetForm({ kind, drivers, trucks, hubNames, hub = "", onDone }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ hub, link: "", name: "", phone: "", licence: "", exp: "0", rating: "0", reg: "", type: "truck" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const set = (k) => (e) => setF((x) => ({ ...x, [k]: e.target.value, ...(k === "hub" ? { link: "" } : {}) }));
  const isDriver = kind === "driver";
  // Only people and trucks that are not yet paired, from the chosen hub.
  const freeTrucks = trucks.filter((x) => x.home_hub_id === f.hub && !x.driver_id);
  const freeDrivers = drivers.filter((x) => x.home_hub_id === f.hub && !x.truck_id);
  const options = isDriver ? freeTrucks : freeDrivers;
  const valid = f.hub && (isDriver ? f.name.trim() && /^\d{10}$/.test(f.phone) && f.licence.trim() : f.reg.trim());

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setErr("");
    try {
      if (isDriver) {
        await addDriver({ name: f.name.trim(), phone: f.phone, licence_number: f.licence.trim(), experience_years: Number(f.exp) || 0, rating: Number(f.rating) || 0, status: "on_duty", home_hub_id: f.hub, ...(f.link ? { truck_id: f.link } : {}) });
      } else {
        await addTruck({ registration_number: f.reg.trim(), vehicle_type: f.type, status: "idle", home_hub_id: f.hub, ...(f.link ? { driver_id: f.link } : {}) });
      }
      setOpen(false);
      setF((x) => ({ ...x, name: "", phone: "", licence: "", exp: "0", rating: "0", reg: "", link: "" }));
      await onDone();
    } catch (x) {
      setErr(x.message === "offline" ? t("fleet.offline") : x.message);
    } finally { setBusy(false); }
  };

  if (!open) {
    return <button className="ghost-btn" onClick={() => setOpen(true)}><Plus size={14} />{t(isDriver ? "fleet.addDriver" : "fleet.addTruck")}</button>;
  }
  return (
    <form className="fleet-form" onSubmit={submit}>
      {isDriver ? (<>
        <label className="field"><span>{t("th.name")}</span><input value={f.name} onChange={set("name")} required /></label>
        <label className="field"><span>{t("th.phone")}</span><input value={f.phone} onChange={set("phone")} inputMode="numeric" maxLength={10} placeholder="10 digits" required /></label>
        <label className="field"><span>{t("th.licence")}</span><input value={f.licence} onChange={set("licence")} required /></label>
        <label className="field"><span>{t("th.exp")}</span><input type="number" min="0" value={f.exp} onChange={set("exp")} /></label>
        <label className="field"><span>{t("th.rating")}</span><input type="number" min="0" max="5" step="0.1" value={f.rating} onChange={set("rating")} /></label>
      </>) : (<>
        <label className="field"><span>{t("fleet.reg")}</span><input value={f.reg} onChange={set("reg")} placeholder="WB-12-AB-1234" required /></label>
        <label className="field"><span>{t("th.type")}</span>
          <select value={f.type} onChange={set("type")}>{VEHICLES.map((v) => <option key={v} value={v}>{t(`vt.${v}`)}</option>)}</select></label>
      </>)}
      <label className="field"><span>{t("th.hub")}</span>
        <select value={f.hub} onChange={set("hub")} required disabled={!!hub}>
          <option value="">{t("fleet.chooseHub")}</option>
          {Object.entries(hubNames).map(([id, n]) => <option key={id} value={id}>{t.d(n)}</option>)}
        </select></label>
      <label className="field"><span>{t(isDriver ? "fleet.linkTruck" : "fleet.linkDriver")}</span>
        <select value={f.link} onChange={set("link")} disabled={!f.hub}>
          <option value="">{t("fleet.noLink")}</option>
          {options.map((o) => <option key={o.id} value={o.id}>{isDriver ? `${o.id} · ${o.registration_number}` : `${o.id} · ${t.d(o.name)}`}</option>)}
        </select></label>
      {err && <p className="form-err" role="alert">{err}</p>}
      <div className="fleet-form-actions">
        <button className="ghost-btn on" type="submit" disabled={!valid || busy}>{t("fleet.save")}</button>
        <button className="ghost-btn" type="button" onClick={() => { setOpen(false); setErr(""); }}>{t("fleet.cancel")}</button>
      </div>
    </form>
  );
}

// Remove asks first; the backend refuses (409) while the person or truck is on an active order or trip.
export function RemoveButton({ label, confirmText, remove, onDone }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const click = async () => {
    if (!window.confirm(confirmText)) return;
    setBusy(true);
    try { await remove(); await onDone(); } catch (x) { window.alert(x.message === "offline" ? t("fleet.offline") : x.message); } finally { setBusy(false); }
  };
  return <button className="ghost-btn danger" disabled={busy} onClick={click} aria-label={label} title={t("fleet.remove")}><Trash2 size={14} /></button>;
}
