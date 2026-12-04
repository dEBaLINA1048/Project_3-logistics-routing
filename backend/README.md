# PrithibiRoute Backend

Backend API for Dynamic Route-Optimization & CO₂ Footprint Estimator for Fleet Logistics.

## Development

Activate the existing Windows virtual environment in PowerShell:

```powershell
.\venv\Scripts\Activate.ps1
```

Install dependencies and run tests:

```powershell
python -m pip install -r requirements.txt
python -m pytest
```

Start the development server:

```powershell
python -m uvicorn app.main:app --reload
```

The API documentation is available at `http://127.0.0.1:8000/docs`.

## API endpoints

- `GET /health`
- `POST /routes/compare`
- `POST /routes/optimize`
- `POST /routes/network`
- `GET /api/v1/dashboard/summary`
- `GET /api/v1/drivers`
- `POST /api/v1/drivers`
- `GET /api/v1/trucks`
- `POST /api/v1/trucks`
- `GET /api/v1/trips`
- `POST /api/v1/trips`
- `GET /api/addresses?q=Par` (address suggestions from the catalogue)
- `GET /api/addresses/{address_id}`
- `GET /api/orders`
- `POST /api/orders/generate`
- `DELETE /api/orders/{order_id}/reservation`
- `POST /api/orders`
- `GET /api/orders/{order_id}`
- `GET /api/orders/{order_id}/route`
- `PATCH /api/orders/{order_id}/status`
- `GET /api/hubs`
- `GET /api/hubs/mother`
- `GET /api/hubs/sub`
- `GET /api/v1/facilities`
- `POST /api/v1/facilities`
- `GET /api/v1/journeys`
- `POST /api/v1/journeys`
- `POST /routes/tier-plan`

Fleet list/dashboard APIs read records from PostgreSQL by default. Route comparison
and optimization are still synthetic connectivity responses. The initial
fleet and trip entries are fictional sample records; their contact numbers,
licences, vehicle registrations, and route estimates are not real and must not
be used to contact anyone or make operational decisions.

The `/api/v1/facilities` endpoints manage West Bengal logistics locations across
five network tiers: fulfilment centres, sort centres, delivery stations,
neighbourhood partner hubs, and micro-fulfilment centres.

## Customer orders and delivery addresses

The backend's address catalogue (`data/demo/addresses.json`) provides optional
suggestions for common localities. It is not the delivery-area whitelist:
customers can use a suggested address or submit a typed address that is not in
the catalogue. Typed addresses are resolved at order submission through the
Nominatim-compatible `GEOCODER_URL` (defaults to the public Nominatim search
service), and only results inside the configured West Bengal bounds are
accepted. The address text is sent to that geocoder; configure an approved or
local service if customer-address privacy or provider policy requires it.

Geocoded customer locations are saved with their order for order history and
routing, but are not added to the static `addresses` catalogue. Mother Hub and
Subhub locations remain managed through the facilities/hub catalog.

The frontend asks `GET /api/addresses?q=...` for Photon autocomplete
suggestions from OpenStreetMap while the customer types. This does not require
a Google API key. Search results are restricted to India and filtered to
West Bengal; the dropdown includes OpenStreetMap attribution. Search text is
sent to the public Photon service while typing, so use a self-hosted Photon
instance or another approved provider for higher-volume or privacy-sensitive
deployments.

Selecting a Photon suggestion sends its mapped coordinates with the order, so
the backend does not need to look up that label a second time. For a typed
address that has no suggestion, the backend tries the configured
Nominatim-compatible `GEOCODER_URL`, then Photon. If neither can locate it, the
customer can keep the typed label and click the delivery point on the map; the
backend reverse-checks that pin is in West Bengal before routing. Configure
`GEOCODER_URL` and `GEOCODER_USER_AGENT` in `backend/.env`. Resolved customer
addresses and coordinates are saved with their orders, not added to the static
address catalogue.

Creating an order: `POST /api/orders/generate` reserves an order ID, then
`POST /api/orders` picks the nearest Mother Hub, routes NORMAL orders through
its best Subhub (URGENT/HIGH/CRITICAL go direct), assigns the best-rated free
on-duty driver with an idle truck, and saves the road route. A driver/truck is
busy while one of its orders is ASSIGNED or IN_TRANSIT; marking the order
DELIVERED or CANCELLED (`PATCH /api/orders/{id}/status`) frees them.

## Deploying on Render with PostgreSQL

1. Render dashboard: New > PostgreSQL. Create it in the same region as the backend service.
2. Backend web service > Environment:
   - `DATA_SOURCE=postgres`
   - `DATABASE_URL` = the database's **Internal Database URL** (`postgres://...` is accepted as is)
   - `DB_AUTO_MIGRATE=true` (the free plan has no shell, so the API migrates at startup;
     Render's database user owns the database, so it may create tables)
   - `POSTGRES_SEED_DEMO_DATA=true` (sample fleet, hubs and addresses on the first start only)
   - `CORS_ORIGINS` = the deployed frontend's address
3. Save and redeploy. `GET /health` should report `"dataset_status": "postgres"`.

The migration never drops tables or deletes rows, so running it on every start is safe.

## Running without a PostgreSQL server

Set `DATA_SOURCE=sqlite` in `backend/.env` to keep everything in
`data/prithibiroute.sqlite`. The file is created, migrated and seeded on first
start; delete it to start over. Use PostgreSQL for anything shared.

## PostgreSQL

PostgreSQL is the only relational store for fleet, facilities, hubs, orders,
and order routes. Configure the runtime connection with `DATABASE_URL` in
`backend/.env`; do not use a superuser account for the API:

```sql
CREATE ROLE prithibiroute_app LOGIN PASSWORD 'choose_a_strong_local_password'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
CREATE DATABASE prithibiroute_db OWNER postgres;
GRANT CONNECT ON DATABASE prithibiroute_db TO prithibiroute_app;
```

Run the schema migration using a database account with DDL privileges. The
runtime role only needs `CONNECT`, schema `USAGE`, table `SELECT/INSERT/UPDATE/
DELETE`, and sequence `USAGE/SELECT/UPDATE`. Use `MIGRATION_DATABASE_URL` only
for migrations; leave it unset for normal API startup. `backend/.env` is ignored
by Git, and `.env.example` contains placeholders only.

```powershell
Copy-Item .env.example .env
# Set DATABASE_URL to the dedicated application role.
# Set MIGRATION_DATABASE_URL temporarily to a migration-capable connection.
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m scripts.migrate_order_management
# Remove/unset MIGRATION_DATABASE_URL after the migration.
python -m uvicorn app.main:app --reload
```

The migration creates the schema without deleting existing tables or rows, then
converts existing tier-1 facilities into Mother Hubs and tier-3/4/5 facilities
into Subhubs. Each Subhub is linked to its geographically nearest Mother Hub.
Startup verifies PostgreSQL and refuses an unmigrated schema rather than trying
DDL with the runtime role. `POSTGRES_SEED_DEMO_DATA=true` seeds the existing
fictional fixture records only when all existing fleet collections are empty;
it never mixes sample records into a partially populated database. Set
`DATA_SOURCE=demo` only for explicit offline tests.

To replace the existing demo hub/facility catalog with the approved West Bengal
catalog, run:

```powershell
python -m scripts.replace_hub_catalog
```

The checked-in sample fleet uses fictional names and synthetic 10-digit
contact-number values. Licence and vehicle registration values are fictional.
Do not call the listed numbers or use these records as real fleet credentials.
After making the sample data more presentable, update an existing local
database once with:

```powershell
python -m scripts.update_seeded_fleet
```

The script updates only rows with the original `driver-demo-*`,
`truck-demo-*`, and `trip-demo-*` IDs, renames those IDs, and updates their
references. It leaves records created with other IDs unchanged. It requires
`UPDATE` permission on the application database; if necessary, grant it from
an administrative PostgreSQL session:

```sql
GRANT UPDATE ON ALL TABLES IN SCHEMA public TO prithibiroute_app;
```

### Importing and using the OSM road network

The supplied `.osm.pbf` is read-only. Import it into the project's derived
SQLite road-graph file (not PostgreSQL fleet data).

Simple Windows setup (whole of West Bengal, about 130 MB download):

1. Download `west_bengal-latest.osm.pbf` (free) from
   https://download.openstreetmap.fr/extracts/asia/india/ into your Downloads
   folder.
2. In the `backend` folder, run:

```powershell
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m scripts.import_osm_pbf --pbf "%USERPROFILE%\Downloads\west_bengal-latest.osm.pbf"
```

The default bounding box now covers all of West Bengal
(`85.7,21.4,89.95,27.4`), so the command above needs no extra flags. Supply
`--bbox MIN_LON MIN_LAT MAX_LON MAX_LAT` to import a smaller or different
region. Re-running the importer rebuilds the derived `data/road_network.sqlite`
file (this file is generated, not committed to git). Do not point `--output`
at the source PBF or PostgreSQL database.

`POST /routes/network` accepts source/destination labels, their latitude and
longitude coordinates, and `preference` (`fastest` or `shortest`). The frontend
must geocode place selections and send their coordinates. The API snaps each
point to a road within 2 km, follows one-way directions, and returns a route
geometry and distance. Travel time uses OSM maxspeed tags or documented
road-class defaults; it is not live traffic. Fuel and CO₂ are returned as
`null` until the ML models are integrated. The existing `/routes/compare` and
`/routes/optimize` endpoints remain synthetic connectivity responses.

`POST /routes/network/alternatives` returns up to three genuinely different
road routes between the same two points: after the best route is found, its
roads are penalised and the search runs again, so the next option uses
different roads where they exist. Each route carries `preference` values
`fastest`, `alternative-2`, `alternative-3`. When a trip has no real
alternative road (for example a single road between two places), the response
honestly returns fewer routes instead of inventing a detour, and the frontend
shows what is real.

### Customer orders and priority routes

The Admin Dashboard's **Orders** tab reserves a unique ID in PostgreSQL before
showing the form. `POST /api/orders` geocodes the entered address, selects the
nearest active Mother Hub with Haversine distance, and calculates road legs
against the imported directed OSM graph. If the local graph is missing or
cannot route a leg, the configured `ROUTING_URL` OSRM-compatible road service
is used. Normal orders choose the shortest actual routable path through an
active Subhub attached to that Mother Hub.
High and Critical orders skip Subhubs and use a direct road route. Critical
orders remain visibly marked as critical.

Each order is assigned to the highest-rated eligible on-duty driver and an idle
truck compatible with that driver's recorded truck assignment. Drivers or
trucks already assigned to an `ASSIGNED`/`IN_TRANSIT` order or a `planned`/
`in_progress` trip are skipped. The response includes driver and truck IDs and
display details; if no eligible pair is available, order creation returns HTTP
409.

The order-create response includes the actual route candidates used for
selection, with distance, duration, geometry, and stops. Normal orders compare
their active Subhub routes; direct routes request alternatives from the routing
service or use distinct fastest/shortest local OSM paths. The service may return
fewer than three distinct routes. Fuel and CO2 remain `null` until validated
vehicle-specific estimates are available.

No order is persisted if geocoding fails, no active hub exists, or neither
routing service can produce a route, or no eligible driver is available. The
route distance, estimated duration,
stops, and geometry are stored in `orders` and `order_routes`. Duration comes
from the selected routing source and is not live traffic. Customer addresses
are sent to the configured Nominatim-compatible `GEOCODER_URL`; when the local
OSM graph cannot route a leg, its coordinates are sent to `ROUTING_URL`.
Configure an approved/local geocoder if address privacy or rate limits require
it, and use a local OSRM service if routing coordinates must remain on-premises.
Import an OSM PBF covering the hubs and customer area to prefer local routing.

The relational schema adds `mother_hubs`, `sub_hubs`, `order_id_reservations`,
`orders`, and `order_routes`, with foreign keys, uniqueness, checks, and
priority/hub/date indexes. Existing `facilities` remain the source of hub
locations; no coordinates are hardcoded in application logic.

The existing sign-in is a frontend-only demonstration and is not enforced by
the API. Do not expose this backend publicly as an authenticated production
service until server-side authentication and admin authorization are added.

### Adding fleet records

Use the `POST` endpoints in `/docs` to add drivers, trucks, or trips. The API
generates record IDs and saves each new record to PostgreSQL. Driver phone values
must contain exactly 10 digits. The driver, truck, and trip `GET` endpoints
will include newly created records. Writes return `503` in explicit demo mode.

Example driver request:

```json
{
  "name": "Example Driver",
  "phone": "9876543210",
  "licence_number": "FAKE-LIC-100",
  "experience_years": 3,
  "rating": 4.5,
  "status": "off_duty"
}
```

The existing fake demo records are not automatically replaced or edited by
these create endpoints.

Truck payload capacity is stored and returned using the field name `Payload`
(kilograms). If your PostgreSQL database already has the older `capacity_kg`
column, stop the backend and run this one-time migration before restarting:

```sql
ALTER TABLE trucks RENAME COLUMN capacity_kg TO "Payload";
```

This renames the column and preserves its existing values. Alternatively, the
project migration command can be used by a database login with `ALTER`
permission: `python -m scripts.migrate_truck_payload`. New truck requests
should send `"Payload": 5000`.

## Routing baseline

`app.services.road_network.build_road_graph` builds a directed NetworkX graph
from already-loaded edge records. Each edge must include `source_node`,
`target_node`, `length_km`, `travel_time_minutes`,
`fuel_consumption_liters`, and `co2_emissions_kg`.

`app.services.routing.find_routes` returns fastest, greenest, and balanced
candidate routes for node IDs in that graph. The graph service is not yet
connected to the HTTP route endpoints. The graph builder does not download
data, geocode places, or predict missing fuel/emissions values.
