# Dashboard (E1 - member 3)
React + Mapbox GL (or Cesium for 3D): live map, drone position, risk heatmap, alert timeline.
Data: REST + WebSocket from `python/src/aerosentinel/api` (OpenAPI at `/docs`); types from `docs/json_schema/*.json`.
## Run

```bash
npm install
npm run dev
```

The Vite development server runs on `http://localhost:5173` and proxies `/api` to
`http://localhost:8000`. Start the backend with `make api` before using live data.
