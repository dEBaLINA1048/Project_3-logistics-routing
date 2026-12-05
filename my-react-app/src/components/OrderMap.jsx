import { useEffect, useMemo, useState } from "react";
import { TRUCK_SVG, along, homeIcon, pin, sourceIcon, useTripProgress } from "../mapIcons";
import { MapContainer, TileLayer, Polyline, Marker, Tooltip, GeoJSON, ZoomControl, useMap, useMapEvents } from "react-leaflet";
import { LoaderCircle } from "lucide-react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useT } from "../i18n";
import { chosenStops, routeArrows } from "../orderRoute";
import { PREFS, orderLines } from "../hooks";
import { regionOf } from "../data/places";
import GoMap from "./GoMap";
import wbDistricts from "../assets/wb-districts.json";

const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const ATTRIB = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors &middot; district boundaries <a href="https://www.geoboundaries.org">geoBoundaries</a> CC-BY 4.0';
// The map stays on West Bengal; below this zoom a district click zooms in, at/above it drops the pin.
const WB_BOUNDS = L.latLngBounds([[21.2, 85.2], [27.8, 90.2]]);
const DISTRICT_ZOOM = 9;
const WB_LABEL = [24.7, 87.9];


const arrowIcon = (deg) => L.divIcon({ className: "", html: `<div class="route-arrow" style="transform:rotate(${deg.toFixed(0)}deg)">▲</div>`, iconSize: [16, 16], iconAnchor: [8, 8] });

// Keeps whatever is on the map in view; with nothing on it, the whole of West Bengal.
function Frame({ points }) {
  const map = useMap();
  const key = JSON.stringify(points);
  useEffect(() => {
    const fit = () => {
      map.invalidateSize();
      if (points.length === 1) map.setView(points[0], 15, { animate: true });
      else if (points.length > 1) map.fitBounds(L.latLngBounds(points), { padding: [30, 30], maxZoom: 15, animate: true });
      else map.fitBounds(WB_BOUNDS, { padding: [6, 6], animate: true });
    };
    fit();
    // Refit when the box is resized (e.g. the map appears in a modal that is still laying out).
    const ro = new ResizeObserver(() => { map.invalidateSize(); if (points.length > 1) map.fitBounds(L.latLngBounds(points), { padding: [30, 30], maxZoom: 15, animate: false }); });
    ro.observe(map.getContainer());
    return () => ro.disconnect();
  }, [map, key]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

// West Bengal districts (bundled geoBoundaries ADM2 data, CC-BY 4.0): coloured fills with
// district names at state zoom; clicking a district zooms into it, clicking deeper drops the pin.
function DistrictLayer({ zoomed, onSelectLocation, pinMode }) {
  const map = useMap();
  const onEach = (feature, layer) => {
    layer.on({
      click: (e) => {
        L.DomEvent.stopPropagation(e);
        if (pinMode || map.getZoom() >= DISTRICT_ZOOM) onSelectLocation?.({ latitude: e.latlng.lat, longitude: e.latlng.lng });
        else map.fitBounds(layer.getBounds(), { padding: [24, 24], maxZoom: 11 });
      },
    });
  };
  return (<>
    <GeoJSON key={zoomed ? "z" : "s"} data={wbDistricts} bubblingMouseEvents={false} onEachFeature={onEach}
      style={(f) => ({ color: "#ffffff", weight: 1.2, fillColor: f.properties.color, fillOpacity: zoomed ? 0.16 : 0.42 })} />
    {!zoomed && <Marker position={WB_LABEL} interactive={false} icon={L.divIcon({ className: "", html: '<div class="state-label">West Bengal</div>' })} />}
    {!zoomed && wbDistricts.features.map((f) => (
      <Marker key={f.properties.district} position={f.properties.label} interactive={false}
        icon={L.divIcon({ className: "", html: `<div class="district-label">${f.properties.district}</div>` })} />
    ))}
  </>);
}

function ZoomTracker({ onZoom }) {
  const map = useMap();
  useMapEvents({ zoomend: () => onZoom(map.getZoom()) });
  useEffect(() => onZoom(map.getZoom()), [map, onZoom]);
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

// While typing: every suggested address is a numbered pin, the highlighted one larger.
// Once an address is picked: just that pin, which another map click moves. With an `order`:
// its road route from the mother hub to the customer. The map pans, pinch-zooms and scroll-zooms.
// One route on the map: the recommended option until the driver picks one himself, then his pick.

export default function OrderMap({ suggestions = [], active = -1, onPick, onSelectLocation, picked, order, pref = null, locating = false, pinMode = false, wrapRef, hubs = [] }) {
  const t = useT();
  const [zoomed, setZoomed] = useState(false);
  const stops = useMemo(() => (order ? chosenStops(order) : []), [order]);
  const line = useMemo(() => {
    if (!order) return [];
    // The same ranking as the planner: Optimised is the road with the least time, then Balanced, then Longest.
    const lines = orderLines(order, regionOf({ destination: (order.customer_address ?? "").slice(0, 160) }));
    if (lines.length) return lines[Math.min(Math.max(PREFS.indexOf(pref ?? "fastest"), 0), lines.length - 1)];
    return order.route_coordinates ?? [];
  }, [order, pref]);
  const showGoMap = order && line.length > 1;
  const driven = useTripProgress(order); // truck on the road once the order is In transit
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
    <div className="map-wrap order-map" ref={wrapRef}>
      <MapContainer className="map" center={WB_BOUNDS.getCenter()} zoom={7} minZoom={6.5} maxBounds={WB_BOUNDS} maxBoundsViscosity={0.8} scrollWheelZoom doubleClickZoom zoomControl={false} attributionControl={false}>
        <TileLayer url={TILES} attribution={ATTRIB} maxZoom={19} />
        <div className="osm-credit">© OpenStreetMap · geoBoundaries</div>
        <ZoomControl key={t.lang} position="bottomright" zoomInTitle={t("map.zoomIn")} zoomOutTitle={t("map.zoomOut")} />
        <Frame points={points} />
        <ZoomTracker onZoom={(z) => setZoomed(z >= DISTRICT_ZOOM)} />
        {!order && <DistrictLayer zoomed={zoomed} onSelectLocation={onSelectLocation} pinMode={pinMode} />}
        {onSelectLocation && <MapClickPicker onSelectLocation={onSelectLocation} />}
        {!order && hubs.map((h) => (
          <Marker key={h.id} position={[h.latitude, h.longitude]} icon={pin("mk-hub", "M", 22)}>
            <Tooltip>{t.d(h.name)}</Tooltip>
          </Marker>
        ))}

        {order ? (<>
          {line.length > 1 && <>
            <Polyline positions={line} pathOptions={{ color: "#fff", weight: 9, opacity: 0.9 }} interactive={false} />
            <Polyline positions={line} pathOptions={{ color: "#25397A", weight: 5, lineCap: "round" }} />
            {routeArrows(line).map((a, i) => <Marker key={`arrow-${i}`} position={a.at} interactive={false} keyboard={false} icon={arrowIcon(a.deg)} />)}
          </>}
          {stops.map((s) => (
            <Marker key={s.stop_type} position={[s.latitude, s.longitude]}
              icon={s.stop_type === "CUSTOMER" ? homeIcon(28) : s.stop_type === "MOTHER_HUB" ? sourceIcon(28) : pin("mk-hub sub", "S", 28)}>
              <Tooltip>{t(`map.stop.${s.stop_type}`)} · {t.d(s.name)}</Tooltip>
            </Marker>
          ))}
          {driven != null && line.length > 1 && <Marker position={along(line, driven)} zIndexOffset={1000} keyboard={false} icon={pin("mk-truck", TRUCK_SVG, 34)}><Tooltip>{t("map.truck")}</Tooltip></Marker>}
          {!stops.length && <Marker position={[order.customer_latitude, order.customer_longitude]} icon={homeIcon(28)} />}
        </>) : pickedHasCoordinates ? (
          <Marker position={[picked.latitude, picked.longitude]} icon={homeIcon(30)}>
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
          : locating ? <span><LoaderCircle size={13} className="spin" /> {t("map.locating")}</span>
          : pickedHasCoordinates ? <span><b>{t("ord.selected")}</b> · {t.d(picked.full_address)}</span>
          : pinMode ? <span>{t("map.pinHint")}</span>
          : picked ? <span>{t("map.pinHint")}</span>
          : suggestions.length ? <span>{t("map.suggest", { n: suggestions.length })}</span>
          : <span>{t("map.typeHint")}</span>}
      </div>
      {showGoMap && <GoMap line={line} color="#25397A" />}
    </div>
  );
}
