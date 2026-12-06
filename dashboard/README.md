# AeroSentinel operator dashboard

The React and Leaflet dashboard uses the local FastAPI service. Overview shows
the regional alert stream. Missions, Incidents, Replay, and Experiments use
run-scoped records.

## Run locally

Start the API as described in the [project setup](../README.md). In a
terminal in `dashboard`, run `npm ci` and `npm run dev`. Open
`http://localhost:5173`. Vite proxies `/api` to the API on
`127.0.0.1:8000`. OpenStreetMap basemap tiles require internet access.
If `AEROSENTINEL_API_KEY` is enabled on the API, set `VITE_API_KEY` in
`dashboard/.env` (or `aerosentinel_api_key` in browser `localStorage`) so REST
and WebSocket calls include the API key automatically.

## Compare landslide risk

In **Overview → Zone risk**, select **Landslide**, then choose an area from
**Monitoring region**. The score runs from 0 to 100 for the Darjeeling training
map. Its inputs show the latest measured rainfall, recent soil moisture from
that area, and the configured terrain susceptibility. When local soil data is
missing, the model uses its training baseline and labels that input. Compare
the Hilly Region during a storm and after the weather clears to see the effect
of soil that remains wet.

## Fly a saved scenario

1. Start L_AeroValley with its file bridge enabled as described in the
   [experiment guide](../docs/experiments.md).
2. In Scenario Studio, load the L_AeroValley starter and save it. To relocate a
   different draft, select **Center scenario on Unreal dock**, inspect its hazard
   locations and bounds, then save it.
3. Choose **Configure mission**, select **Unreal Engine · L_AeroValley**, and
   check the dock coordinates and bridge status. Preview the route, then choose
   **Start Unreal mission**.
4. In **Mission control and telemetry**, follow the start command to its
   acknowledgement. Pick a point inside the blue mission boundary or enter
   its coordinates, then choose **Request investigation**. After Unreal
   acknowledges the command, **Change investigation target** redirects an
   investigation already in progress.
   Resume patrol, return to dock, or stop after return. Sensor health shows
   capture times, missing samples, and recorded reasons.
5. In **Replay**, select the recorded Unreal run. Scrub or play to see positions,
   available measurements, frames, incidents, and command outcomes at the cursor.
   **Open recorded flight** in Missions links to the final recorded state. Use
   **Link to this moment** in Replay to bookmark a selected time. A headless
   world started with `-nullrhi` provides no rendered camera frames.

Choose **Python numerical simulation** for the standalone numerical workflow.
Native flights distinguish geographic altitude from height above home.

## Verify

`npm run build` type-checks and builds the production dashboard. On Node 22.18+
or Node 24+, run `node --experimental-strip-types --test tests/replayTimeline.test.mjs`
for replay ordering, delayed frames, and acknowledgement history.
