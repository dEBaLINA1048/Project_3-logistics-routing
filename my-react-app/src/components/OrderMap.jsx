import { useEffect, useMemo } from "react";
import { MapContainer, TileLayer, Polyline, Marker, Tooltip, ZoomControl, useMap, useMapEvents } from "react-leaflet";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useT } from "../i18n";

const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const ATTRIB = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';
const KOLKATA = [22.5726, 88.3639];

const pin = (cls, html = "", size = 26) => L.divIcon({ className: "", html: `<div class="mk ${cls}">${html}</div>`, iconSize: [size, size], iconAnchor: [size / 2, size / 2] });

// Keeps whatever is on the map in view, with a sensible zoom for a single point.
function Frame({ points }) {
  const map = useMap();
  const key = JSON.stringify(points);
  useEffect(() => {
    const fit = () => {
      map.invalidateSize();
      if (points.length === 1) map.setView(points[0], 15, { animate: true });
      else if (points.length > 1) map.fitBounds(L.latLngBounds(points), { padding: [30, 30], maxZoom: 15, animate: true });
    };
    fit();
    const ro = new ResizeObserver(() => map.invalidateSize());
    ro.observe(map.getContainer());
    return () => ro.disconnect();
  }, [map, key]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

function MapClickPicker({ onSelectLocation }) {
  useMapEvents({
    click(event) {
      onSelectLocation?.({
        latitude: event.latlng.lat,
        longitude: event.latlng.lng,
      });
    },
  });
  return null;
}

// The stops of the route the backend chose for an order (its saved options carry the hub coordinates).
const chosenStops = (o) => {
  const want = o.route_type === "STANDARD" ? "SHORTEST" : "FASTEST";
  const opt = o.route_options?.find((r) => r.recommendations?.includes(want)) ?? o.route_options?.[0];
  return opt?.stops ?? [];
};

// While typing: every suggested address is a numbered pin, the highlighted one larger.
// Once an address is picked: just that pin. With an `order`: its road route from the mother hub to the customer.
export default function OrderMap({ suggestions = [], active = -1, onPick, onSelectLocation, picked, order }) {
  const t = useT();
  const stops = useMemo(() => (order ? chosenStops(order) : []), [order]);
  const line = order?.route_coordinates ?? [];
  const pickedHasCoordinates = picked
    && Number.isFinite(picked.latitude)
    && Number.isFinite(picked.longitude);
  const mappedSuggestions = suggestions.filter(
    (address) => Number.isFinite(address.latitude) && Number.isFinite(address.longitude),
  );

  let points;
  if (order) points = line.length ? [line[0], line[line.length - 1], ...stops.map((s) => [s.latitude, s.longitude])] : [[order.customer_latitude, order.customer_longitude]];
  else if (pickedHasCoordinates) points = [[picked.latitude, picked.longitude]];
  else if (mappedSuggestions.length) points = mappedSuggestions.map((a) => [a.latitude, a.longitude]);
  else points = [];

  return (
    <div className="map-wrap order-map">
      <MapContainer className="map" center={KOLKATA} zoom={11} scrollWheelZoom={false} zoomControl={false}>
        <TileLayer url={TILES} attribution={ATTRIB} maxZoom={19} />
        <ZoomControl key={t.lang} position="bottomright" zoomInTitle={t("map.zoomIn")} zoomOutTitle={t("map.zoomOut")} />
        <Frame points={points} />
        {onSelectLocation && <MapClickPicker onSelectLocation={onSelectLocation} />}

        {order ? (<>
          {line.length > 1 && <>
            <Polyline positions={line} pathOptions={{ color: "#fff", weight: 9, opacity: 0.9 }} interactive={false} />
            <Polyline positions={line} pathOptions={{ color: "#25397A", weight: 5, lineCap: "round" }} />
          </>}
          {stops.map((s) => (
            <Marker key={s.stop_type} position={[s.latitude, s.longitude]}
              icon={s.stop_type === "CUSTOMER" ? pin("mk-drop", "◆", 28) : pin(s.stop_type === "MOTHER_HUB" ? "mk-hub" : "mk-hub sub", s.stop_type === "MOTHER_HUB" ? "M" : "S", 28)}>
              <Tooltip>{t(`map.stop.${s.stop_type}`)} · {t.d(s.name)}</Tooltip>
            </Marker>
          ))}
          {!stops.length && <Marker position={[order.customer_latitude, order.customer_longitude]} icon={pin("mk-drop", "◆", 28)} />}
        </>) : pickedHasCoordinates ? (
          <Marker position={[picked.latitude, picked.longitude]} icon={pin("mk-drop", "◆", 30)}>
            <Tooltip permanent direction="top" offset={[0, -14]}>{t.d(picked.name)}</Tooltip>
          </Marker>
        ) : mappedSuggestions.map((a, i) => (
          <Marker key={a.id ?? a.full_address ?? i} position={[a.latitude, a.longitude]} zIndexOffset={i === active ? 1000 : 0}
            icon={pin(`mk-stop ${i === active ? "prio" : ""}`, String(i + 1), i === active ? 30 : 24)}
            eventHandlers={{ click: () => onPick?.(a) }}>
            <Tooltip permanent={i === active} direction="top" offset={[0, -12]}>{t.d(a.name)}</Tooltip>
          </Marker>
        ))}
      </MapContainer>
      <div className="map-legend">
        {order ? <span><i className="sw" style={{ background: "#25397A" }} /><b>{order.order_id}</b> · {t("km", { n: order.route_distance_km.toFixed(1) })} · {t("min", { n: Math.round(order.estimated_travel_time_minutes) })}</span>
          : pickedHasCoordinates ? <span><b>{t("ord.selected")}</b> · {t.d(picked.full_address)}</span>
          : picked ? <span>{t("map.pinHint")}</span>
          : suggestions.length ? <span>{t("map.suggest", { n: suggestions.length })}</span>
          : <span>{t("map.typeHint")}</span>}
      </div>
    </div>
  );
}
