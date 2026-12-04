import { Navigation } from "lucide-react";
import { useT } from "../i18n";
import { mapsUrlForLine } from "../orderRoute";

// "Go to map": opens Google Maps directions in a new tab, with waypoints sampled along the
// shown road so Google follows it as closely as its own routing allows.
export default function GoMap({ line, disabled = false }) {
  const t = useT();
  const url = mapsUrlForLine(line);
  if (!url) return null;
  if (disabled) {
    return <button type="button" className="gomap-btn" disabled><Navigation size={14} />{t("goMap")}</button>;
  }
  return (
    <a className="gomap-btn" href={url} target="_blank" rel="noopener noreferrer">
      <Navigation size={14} />{t("goMap")}
    </a>
  );
}
