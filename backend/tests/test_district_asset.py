"""The bundled West Bengal district boundaries used by the order map."""

import json
from pathlib import Path

ASSET = (
    Path(__file__).resolve().parents[2]
    / "my-react-app"
    / "src"
    / "assets"
    / "wb-districts.json"
)

EXPECTED_DISTRICTS = {
    "Alipurduar", "Bankura", "Birbhum", "Cooch Behar", "Dakshin Dinajpur",
    "Darjeeling", "Hooghly", "Howrah", "Jalpaiguri", "Jhargram", "Kalimpong",
    "Kolkata", "Malda", "Murshidabad", "Nadia", "North 24 Parganas",
    "Paschim Bardhaman", "Paschim Medinipur", "Purba Bardhaman",
    "Purba Medinipur", "Purulia", "South 24 Parganas", "Uttar Dinajpur",
}


def test_district_asset_covers_all_23_west_bengal_districts() -> None:
    data = json.loads(ASSET.read_text(encoding="utf-8"))
    assert data["type"] == "FeatureCollection"
    assert "geoBoundaries" in data["source"]
    assert "CC-BY" in data["license"]
    features = data["features"]
    assert {f["properties"]["district"] for f in features} == EXPECTED_DISTRICTS
    for feature in features:
        label = feature["properties"]["label"]
        assert 21.2 <= label[0] <= 27.8 and 85.2 <= label[1] <= 90.2
        assert feature["geometry"]["type"] in {"Polygon", "MultiPolygon"}
        assert feature["properties"]["color"].startswith("#")
