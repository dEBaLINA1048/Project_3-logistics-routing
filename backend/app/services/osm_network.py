"""Import and query a direction-aware road graph from an OSM PBF file."""

import math
import heapq
import re
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Any

import networkx as nx
try:
    import osmium
except ImportError:
    osmium = None

# Default import area: all of West Bengal (plus a small margin), so every demo hub
# and customer in the state routes locally. A smaller area can still be passed with --bbox.
DEFAULT_BBOX = (85.7, 21.4, 89.95, 27.4)
DEFAULT_ROAD_DATABASE = (
    Path(__file__).resolve().parents[2] / "data" / "road_network.sqlite"
)
EXCLUDED_HIGHWAYS = {
    "bridleway",
    "construction",
    "cycleway",
    "footway",
    "pedestrian",
    "planned",
    "proposed",
    "steps",
}
EXCLUDED_ACCESS_VALUES = {"no", "private"}
DEFAULT_SPEED_KPH = {
    "motorway": 90,
    "motorway_link": 45,
    "trunk": 70,
    "trunk_link": 35,
    "primary": 50,
    "primary_link": 30,
    "secondary": 40,
    "secondary_link": 25,
    "tertiary": 35,
    "tertiary_link": 20,
    "unclassified": 25,
    "residential": 25,
    "living_street": 10,
    "service": 15,
    "track": 15,
}
EARTH_RADIUS_KM = 6371.0088


def _inside_bbox(lon: float, lat: float, bbox: tuple[float, float, float, float]) -> bool:
    min_lon, min_lat, max_lon, max_lat = bbox
    return min_lon <= lon <= max_lon and min_lat <= lat <= max_lat


def _parse_maxspeed(value: str | None, highway: str) -> float:
    if value:
        match = re.search(r"\d+(?:\.\d+)?", value)
        if match:
            speed = float(match.group())
            if "mph" in value.casefold():
                speed *= 1.609344
            if speed > 0:
                return speed
    return float(DEFAULT_SPEED_KPH.get(highway, 25))


def _is_routable_way(tags: Any) -> bool:
    highway = tags.get("highway")
    if not highway or highway in EXCLUDED_HIGHWAYS:
        return False
    if any(
        tags.get(key, "").casefold() in EXCLUDED_ACCESS_VALUES
        for key in ("access", "vehicle", "motor_vehicle", "motorcar", "hgv")
    ):
        return False
    return highway in DEFAULT_SPEED_KPH


def _oneway_direction(tags: Any) -> str:
    oneway = tags.get("oneway", "").casefold()
    if oneway in {"yes", "1", "true"}:
        return "forward"
    if oneway == "-1":
        return "reverse"
    if oneway in {"no", "0", "false"}:
        return "both"
    if tags.get("junction", "").casefold() in {"roundabout", "circular"}:
        return "forward"
    if tags.get("highway") == "motorway":
        return "forward"
    return "both"


def _haversine_km(
    first_lat: float,
    first_lon: float,
    second_lat: float,
    second_lon: float,
) -> float:
    lat1, lat2 = math.radians(first_lat), math.radians(second_lat)
    delta_lat = lat2 - lat1
    delta_lon = math.radians(second_lon - first_lon)
    arc = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(min(1.0, arc)))


def import_osm_pbf(
    pbf_path: Path,
    database_path: Path = DEFAULT_ROAD_DATABASE,
    bbox: tuple[float, float, float, float] = DEFAULT_BBOX,
) -> dict[str, int]:
    """Extract public drivable OSM road segments in a bbox to a SQLite file."""
    if osmium is None:
        raise RuntimeError(
            "OSM PBF import is unavailable because the native osmium module "
            "is blocked by this environment."
        )
    if not pbf_path.is_file():
        raise FileNotFoundError(f"OSM PBF file not found: {pbf_path}")
    min_lon, min_lat, max_lon, max_lat = bbox
    if min_lon >= max_lon or min_lat >= max_lat:
        raise ValueError("Bounding box must be ordered min_lon,min_lat,max_lon,max_lat.")

    database_path.parent.mkdir(parents=True, exist_ok=True)
    staging_path = database_path.with_suffix(database_path.suffix + ".tmp")
    if staging_path.exists():
        staging_path.unlink()
    connection = sqlite3.connect(staging_path)
    connection.executescript(
        """
        DROP TABLE IF EXISTS road_edges;
        DROP TABLE IF EXISTS road_nodes;
        CREATE TABLE road_nodes (
            node_id INTEGER PRIMARY KEY,
            latitude REAL NOT NULL,
            longitude REAL NOT NULL
        );
        CREATE TABLE road_edges (
            edge_id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_node INTEGER NOT NULL,
            target_node INTEGER NOT NULL,
            length_km REAL NOT NULL,
            speed_kph REAL NOT NULL,
            highway TEXT NOT NULL,
            way_id INTEGER NOT NULL
        );
        """
    )
    stats = {"nodes": 0, "directed_edges": 0}
    edge_batch: list[tuple[int, int, float, float, str, int]] = []
    node_batch: dict[int, tuple[int, float, float]] = {}

    class RoadHandler(osmium.SimpleHandler):
        def way(self, way: Any) -> None:
            if not _is_routable_way(way.tags):
                return
            located_nodes = []
            for node in way.nodes:
                try:
                    location = node.location
                    lon, lat = location.lon, location.lat
                except (osmium.InvalidLocationError, RuntimeError):
                    continue
                if _inside_bbox(lon, lat, bbox):
                    located_nodes.append((node.ref, lat, lon))
                else:
                    located_nodes.append(None)

            speed = _parse_maxspeed(way.tags.get("maxspeed"), way.tags["highway"])
            direction = _oneway_direction(way.tags)
            for first, second in zip(located_nodes, located_nodes[1:]):
                if first is None or second is None:
                    continue
                first_id, first_lat, first_lon = first
                second_id, second_lat, second_lon = second
                length_km = _haversine_km(
                    first_lat, first_lon, second_lat, second_lon
                )
                if length_km <= 0:
                    continue
                node_batch[first_id] = (first_id, first_lat, first_lon)
                node_batch[second_id] = (second_id, second_lat, second_lon)
                forward = (
                    first_id,
                    second_id,
                    length_km,
                    speed,
                    way.tags["highway"],
                    way.id,
                )
                reverse = (
                    second_id,
                    first_id,
                    length_km,
                    speed,
                    way.tags["highway"],
                    way.id,
                )
                if direction in {"forward", "both"}:
                    edge_batch.append(forward)
                if direction in {"reverse", "both"}:
                    edge_batch.append(reverse)

            if edge_batch and len(edge_batch) >= 5000:
                connection.executemany(
                    """
                    INSERT INTO road_edges
                        (source_node, target_node, length_km, speed_kph, highway, way_id)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    edge_batch,
                )
                connection.executemany(
                    """
                    INSERT OR REPLACE INTO road_nodes (node_id, latitude, longitude)
                    VALUES (?, ?, ?)
                    """,
                    node_batch.values(),
                )
                stats["directed_edges"] += len(edge_batch)
                edge_batch.clear()
                node_batch.clear()

    try:
        handler = RoadHandler()
        handler.apply_file(str(pbf_path), locations=True, idx="flex_mem")
        if edge_batch:
            connection.executemany(
                """
                INSERT INTO road_edges
                    (source_node, target_node, length_km, speed_kph, highway, way_id)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                edge_batch,
            )
            connection.executemany(
                """
                INSERT OR REPLACE INTO road_nodes (node_id, latitude, longitude)
                VALUES (?, ?, ?)
                """,
                node_batch.values(),
            )
            stats["directed_edges"] += len(edge_batch)
        stats["nodes"] = connection.execute(
            "SELECT COUNT(*) FROM road_nodes"
        ).fetchone()[0]
        if stats["directed_edges"] == 0:
            raise ValueError("No routable road segments found inside the bounding box.")
        connection.executescript(
            """
            CREATE INDEX road_edges_source_idx ON road_edges(source_node);
            CREATE INDEX road_edges_target_idx ON road_edges(target_node);
            CREATE INDEX road_nodes_coordinate_idx
                ON road_nodes(latitude, longitude);
            """
        )
        connection.commit()
    except Exception:
        connection.rollback()
        connection.close()
        if staging_path.exists():
            staging_path.unlink()
        raise
    finally:
        connection.close()

    try:
        staging_path.replace(database_path)
    except Exception:
        if staging_path.exists():
            staging_path.unlink()
        raise
    else:
        if staging_path.exists():
            staging_path.unlink()
    return stats


@lru_cache(maxsize=2)
def load_road_graph(database_path: str) -> nx.MultiDiGraph:
    """Load the imported road graph from SQLite and cache it per process."""
    path = Path(database_path)
    if not path.is_file():
        raise FileNotFoundError(
            f"Road graph is not imported yet: {path}. Run scripts.import_osm_pbf."
        )
    graph = nx.MultiDiGraph()
    with sqlite3.connect(path) as connection:
        for node_id, latitude, longitude in connection.execute(
            "SELECT node_id, latitude, longitude FROM road_nodes"
        ):
            graph.add_node(node_id, latitude=latitude, longitude=longitude)
        for source, target, length_km, speed_kph, highway in connection.execute(
            """
            SELECT source_node, target_node, length_km, speed_kph, highway
            FROM road_edges
            """
        ):
            graph.add_edge(
                source,
                target,
                length_km=length_km,
                speed_kph=speed_kph,
                highway=highway,
                travel_time_minutes=length_km / speed_kph * 60,
            )
    if graph.number_of_edges() == 0:
        raise ValueError(f"Road graph database contains no edges: {path}")
    return graph


def _nearest_node(
    graph: nx.MultiDiGraph, latitude: float, longitude: float
) -> tuple[int, float]:
    node_id, distance = min(
        (
            (
                node,
                _haversine_km(
                    latitude,
                    longitude,
                    attributes["latitude"],
                    attributes["longitude"],
                ),
            )
            for node, attributes in graph.nodes(data=True)
        ),
        key=lambda item: item[1],
    )
    if distance > 2:
        raise ValueError(
            f"Nearest mapped road is {distance:.2f} km away; "
            "choose a point closer to the imported road network."
        )
    return node_id, distance


def find_osm_route(
    graph: nx.MultiDiGraph,
    source_latitude: float,
    source_longitude: float,
    destination_latitude: float,
    destination_longitude: float,
    preference: str,
) -> dict[str, Any]:
    """Find a static OSM route ranked by length or posted-speed travel time."""
    if preference not in {"shortest", "fastest"}:
        raise ValueError("OSM route preference must be 'shortest' or 'fastest'.")
    source, source_snap_km = _nearest_node(
        graph, source_latitude, source_longitude
    )
    destination, destination_snap_km = _nearest_node(
        graph, destination_latitude, destination_longitude
    )
    weight = "length_km" if preference == "shortest" else "travel_time_minutes"
    try:
        nodes = nx.shortest_path(graph, source, destination, weight=weight)
    except nx.NetworkXNoPath as error:
        raise ValueError("No directed road route exists between these coordinates.") from error

    distance_km = 0.0
    travel_time_minutes = 0.0
    for start, end in zip(nodes, nodes[1:]):
        edge = min(
            graph.get_edge_data(start, end).values(),
            key=lambda attributes: attributes[weight],
        )
        distance_km += edge["length_km"]
        travel_time_minutes += edge["travel_time_minutes"]
    geometry = [
        [
            graph.nodes[node]["latitude"],
            graph.nodes[node]["longitude"],
        ]
        for node in nodes
    ]
    return {
        "preference": preference,
        "source_node": source,
        "destination_node": destination,
        "source_snap_distance_km": source_snap_km,
        "destination_snap_distance_km": destination_snap_km,
        "distance_km": distance_km,
        "posted_speed_travel_time_minutes": travel_time_minutes,
        "geometry": geometry,
    }


def _snap_database_nodes(
    connection: sqlite3.Connection, latitude: float, longitude: float, limit: int = 32
) -> list[tuple[int, float]]:
    """Nearest road nodes within 2 km, closest first.

    Several candidates are returned because the nearest nodes can sit on tiny
    isolated fragments (a parking aisle or service loop); the search tries
    every candidate and uses the ones that actually connect to the network.
    """
    latitude_radius = 2 / 110.574
    longitude_radius = 2 / (
        111.320 * max(math.cos(math.radians(latitude)), 0.01)
    )
    candidates = connection.execute(
        """
        SELECT node_id, latitude, longitude
        FROM road_nodes
        WHERE latitude BETWEEN ? AND ?
          AND longitude BETWEEN ? AND ?
        """,
        (
            latitude - latitude_radius,
            latitude + latitude_radius,
            longitude - longitude_radius,
            longitude + longitude_radius,
        ),
    )
    ranked = sorted(
        (
            (
                node_id,
                _haversine_km(latitude, longitude, node_lat, node_lon),
            )
            for node_id, node_lat, node_lon in candidates
        ),
        key=lambda item: item[1],
    )
    ranked = [(node_id, km) for node_id, km in ranked if km <= 2][:limit]
    if not ranked:
        raise ValueError(
            "Nearest mapped road is more than 2 km away; "
            "choose a point closer to the imported road network."
        )
    return ranked


def find_osm_route_in_database(
    database_path: Path,
    source_latitude: float,
    source_longitude: float,
    destination_latitude: float,
    destination_longitude: float,
    preference: str,
    penalties: dict[tuple[int, int], float] | None = None,
    _graph_cache: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Find a route over a small in-memory slice of the imported graph."""
    if preference not in {"shortest", "fastest"}:
        raise ValueError("OSM route preference must be 'shortest' or 'fastest'.")
    if not database_path.is_file():
        raise FileNotFoundError(
            f"Road graph is not imported yet: {database_path}. "
            "Run scripts.import_osm_pbf."
        )
    penalties = penalties or {}

    with sqlite3.connect(database_path) as connection:
        source_candidates = _snap_database_nodes(
            connection, source_latitude, source_longitude
        )
        destination_candidates = _snap_database_nodes(
            connection, destination_latitude, destination_longitude
        )
        if preference == "fastest":
            # Admissible A* bound: no public road in the region allows more
            # than 130 km/h, so the heuristic never overestimates. A
            # MAX(speed_kph) query would scan ~18 million rows per search.
            max_speed = 130.0
        else:
            max_speed = 1.0

        # Snap to the nearest nodes on each side, nearest first. If the
        # nearest pair cannot connect (a parking aisle or service loop can be
        # an isolated fragment), progressively farther candidates are tried.
        candidate_pairs = sorted(
            (
                (source_km + destination_km, source, source_km, destination, destination_km)
                for source, source_km in source_candidates
                for destination, destination_km in destination_candidates
                if source != destination
            ),
        )
        if not candidate_pairs and source_candidates and destination_candidates:
            source, source_snap_km = source_candidates[0]
            destination, destination_snap_km = destination_candidates[0]
            if source == destination:
                candidate_pairs = [
                    (0.0, source, source_snap_km, destination, destination_snap_km)
                ]

        # Load the roads around the trip into memory once, then search there.
        # The full West Bengal graph has ~18 million directed edges, so
        # per-node database lookups take tens of seconds per search; a bounded
        # slice loads in about a second and the search itself is instant. A
        # wider slice is tried when the first cannot connect, and the final
        # fallback streams from the database so no route is ever missed.
        node_coordinates: dict[int, tuple[float, float]] = {}
        for node_id in [n for n, _ in source_candidates] + [
            n for n, _ in destination_candidates
        ]:
            node_coordinates[node_id] = connection.execute(
                "SELECT latitude, longitude FROM road_nodes WHERE node_id = ?",
                (node_id,),
            ).fetchone()
        candidate_lats = [c[0] for c in node_coordinates.values()]
        candidate_lons = [c[1] for c in node_coordinates.values()]
        span = max(
            max(candidate_lats) - min(candidate_lats),
            max(candidate_lons) - min(candidate_lons),
        )
        pads = [max(0.05, span * 0.3), max(0.6, span * 2.5)]

        def load_subgraph(pad: float) -> dict[str, Any] | None:
            adjacency: dict[int, list[tuple[int, float, float]]] = {}
            coordinates: dict[int, tuple[float, float]] = {}
            rows = 0
            for (
                src, tgt, length_km, speed_kph, slat, slon, tlat, tlon
            ) in connection.execute(
                """
                SELECT e.source_node, e.target_node, e.length_km, e.speed_kph,
                       s.latitude, s.longitude, t.latitude, t.longitude
                FROM road_nodes AS s
                CROSS JOIN road_edges AS e ON e.source_node = s.node_id
                CROSS JOIN road_nodes AS t ON t.node_id = e.target_node
                WHERE s.latitude BETWEEN ? AND ? AND s.longitude BETWEEN ? AND ?
                """,
                (
                    min(candidate_lats) - pad,
                    max(candidate_lats) + pad,
                    min(candidate_lons) - pad,
                    max(candidate_lons) + pad,
                ),
            ):
                adjacency.setdefault(src, []).append((tgt, length_km, speed_kph))
                coordinates[src] = (slat, slon)
                coordinates[tgt] = (tlat, tlon)
                rows += 1
                if rows > 4_000_000:
                    return None
            return {"pad": pad, "adjacency": adjacency, "coordinates": coordinates}

        def astar(
            neighbours: Any,
            coordinates: dict[int, tuple[float, float]],
            try_source: int,
            try_destination: int,
        ) -> tuple[dict[int, tuple[int, float, float]] | None, dict[int, float]]:
            destination_coordinates = coordinates[try_destination]

            def heuristic(node_id: int) -> float:
                coordinates_ = coordinates[node_id]
                straight_line_km = _haversine_km(
                    coordinates_[0],
                    coordinates_[1],
                    destination_coordinates[0],
                    destination_coordinates[1],
                )
                if preference == "fastest":
                    return straight_line_km / max_speed
                return straight_line_km

            frontier: list[tuple[float, float, int]] = [
                (heuristic(try_source), 0.0, try_source)
            ]
            best_cost = {try_source: 0.0}
            previous: dict[int, tuple[int, float, float]] = {}
            while frontier:
                _, cost, current = heapq.heappop(frontier)
                if cost != best_cost.get(current):
                    continue
                if current == try_destination:
                    return previous, best_cost
                for neighbor, length_km, speed_kph in neighbours(current):
                    if neighbor not in coordinates:
                        continue
                    edge_cost = (
                        length_km / speed_kph
                        if preference == "fastest"
                        else length_km
                    )
                    edge_cost *= penalties.get((current, neighbor), 1.0)
                    candidate_cost = cost + edge_cost
                    if candidate_cost >= best_cost.get(neighbor, math.inf):
                        continue
                    best_cost[neighbor] = candidate_cost
                    previous[neighbor] = (current, length_km, speed_kph)
                    heapq.heappush(
                        frontier,
                        (
                            candidate_cost + heuristic(neighbor),
                            candidate_cost,
                            neighbor,
                        ),
                    )
            return None, best_cost

        def search_pairs(
            neighbours: Any, coordinates: dict[int, tuple[float, float]]
        ) -> tuple[int, float, int, float, dict[int, tuple[int, float, float]]] | None:
            # Nodes reachable from a source that already failed; a destination
            # outside that set can never be reached from it, so skip those pairs.
            exhausted_sources: dict[int, set[int]] = {}
            for _, try_source, try_source_km, try_destination, try_destination_km in candidate_pairs:
                if (
                    try_source in exhausted_sources
                    and try_destination not in exhausted_sources[try_source]
                ):
                    continue
                if try_source not in coordinates or try_destination not in coordinates:
                    continue
                previous, best_cost = astar(
                    neighbours, coordinates, try_source, try_destination
                )
                if previous is None:
                    exhausted_sources[try_source] = set(best_cost)
                    continue
                return (
                    try_source,
                    try_source_km,
                    try_destination,
                    try_destination_km,
                    previous,
                )
            return None

        graph = _graph_cache if _graph_cache is not None else {}
        found: tuple[int, float, int, float, dict[int, tuple[int, float, float]]] | None = None
        found_coordinates: dict[int, tuple[float, float]] = node_coordinates
        for pad in pads:
            if graph.get("pad") != pad:
                loaded = load_subgraph(pad)
                if loaded is None:
                    continue
                graph.clear()
                graph.update(loaded)
            found = search_pairs(
                lambda current: graph["adjacency"].get(current, ()),
                graph["coordinates"],
            )
            if found:
                found_coordinates = graph["coordinates"]
                break

        if found is None:
            # Final fallback: stream the full graph from the database.
            adjacency_sql = """
                SELECT e.target_node, e.length_km, e.speed_kph,
                       n.latitude, n.longitude
                FROM road_edges AS e
                JOIN road_nodes AS n ON n.node_id = e.target_node
                WHERE e.source_node = ?
            """

            def streaming_neighbours(current: int):
                rows = []
                for neighbor, length_km, speed_kph, latitude, longitude in (
                    connection.execute(adjacency_sql, (current,))
                ):
                    node_coordinates[neighbor] = (latitude, longitude)
                    rows.append((neighbor, length_km, speed_kph))
                return rows

            found = search_pairs(streaming_neighbours, node_coordinates)

        if found is None:
            raise ValueError("No directed road route exists between these coordinates.")

        source, source_snap_km, destination, destination_snap_km, previous = found
        path_nodes = [destination]
        path_edges: list[tuple[float, float]] = []
        while path_nodes[-1] != source:
            parent, length_km, speed_kph = previous[path_nodes[-1]]
            path_edges.append((length_km, speed_kph))
            path_nodes.append(parent)
        path_nodes.reverse()
        path_edges.reverse()

        geometry = [
            found_coordinates.get(node) or node_coordinates[node]
            for node in path_nodes
        ]

    return {
        "preference": preference,
        "source_node": source,
        "destination_node": destination,
        "source_snap_distance_km": source_snap_km,
        "destination_snap_distance_km": destination_snap_km,
        "distance_km": sum(length for length, _ in path_edges),
        "posted_speed_travel_time_minutes": sum(
            length / speed * 60 for length, speed in path_edges
        ),
        "geometry": geometry,
        "node_path": path_nodes,
    }


def _route_shared_fraction(route: dict[str, Any], other: dict[str, Any]) -> float:
    """How much of `route`'s distance lies on the same directed edges as `other`."""
    edges = set(zip(route["node_path"], route["node_path"][1:]))
    other_edges = set(zip(other["node_path"], other["node_path"][1:]))
    if not edges or not other_edges:
        return 0.0
    return len(edges & other_edges) / len(edges)


def find_osm_alternative_routes_in_database(
    database_path: Path,
    source_latitude: float,
    source_longitude: float,
    destination_latitude: float,
    destination_longitude: float,
    count: int = 3,
    max_shared_fraction: float = 0.75,
) -> list[dict[str, Any]]:
    """Up to `count` genuinely different road routes, fastest first.

    After each route is found, its edges (both directions) are made 4x slower
    and the search repeats, so the next answer must use different roads where
    they exist. A candidate that still shares most of its directed edges with
    an accepted route is rejected; when nothing new is found the search stops,
    so a trip with only one possible road honestly returns one route.
    """
    if count < 1:
        raise ValueError("Alternative route count must be at least one.")
    penalties: dict[tuple[int, int], float] = {}
    routes: list[dict[str, Any]] = []
    graph_cache: dict[str, Any] = {}  # the loaded road slice is shared by every try
    for _ in range(count * 3):  # bounded extra tries for rejected look-alikes
        route = find_osm_route_in_database(
            database_path,
            source_latitude,
            source_longitude,
            destination_latitude,
            destination_longitude,
            "fastest",
            penalties,
            graph_cache,
        )
        if routes and any(
            _route_shared_fraction(route, kept) >= max_shared_fraction
            for kept in routes
        ):
            break  # no genuinely different road left
        routes.append(route)
        if len(routes) >= count:
            break
        for first, second in zip(route["node_path"], route["node_path"][1:]):
            penalties[(first, second)] = penalties.get((first, second), 1.0) * 4
            penalties[(second, first)] = penalties.get((second, first), 1.0) * 4
    return routes
