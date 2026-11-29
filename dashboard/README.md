# AeroSentinel operator dashboard

React + Leaflet operations console. It uses OpenStreetMap tiles (no Mapbox key)
and the existing local FastAPI service; no demo readings or placeholder
coordinates are generated.

The dashboard consumes:

- `GET /health`
- `GET /regions/{region_id}/alerts`
- `GET /regions/{region_id}/risk`
- `GET /regions/{region_id}/observations?zone_id=...`
- `POST /alerts/{alert_id}/acknowledge?region_id=...`
- `WS /ws/alerts`

Risk scores are associated with real observation positions when available.
Observation history is loaded per risk-reported zone. The API currently does
not expose drone battery/mode/telemetry, a region/zone listing, or a dedicated
historical endpoint, so the dashboard explicitly reports those limitations
rather than inferring fleet status or inventing map locations.

## Run

```bash
npm install
npm run dev
```

The Vite development server runs on `http://localhost:5173` and proxies `/api` to
`http://localhost:8000`. Start the backend with `make api` before using live data.

The dashboard refreshes REST data every 15 seconds; use the refresh button to
sync immediately. Start `npm run build` to typecheck and create a production
build in `dist/`.
