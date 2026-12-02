"""Send a reproducible synthetic rain or water-level spike to the local API."""
import argparse
import json
from datetime import timedelta
from urllib.error import URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from aerosentinel_schemas import GeoPoint, Observation, SensorType, utcnow


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("event", choices=("rain", "flood"))
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--region-id", default="darjeeling-drill")
    args = parser.parse_args()
    run = uuid4().hex[:12]
    zone = f"{args.region_id}/z-{args.event}-{run}"
    if args.event == "rain":
        sensor, metric = SensorType.RAINFALL, "rainfall_mm_per_hour"
        values = [1.0, 1.3, 1.1, 1.2, 1.0, 1.2, 24.0, 32.0]
    else:
        sensor, metric = SensorType.WATER_LEVEL, "water_depth_m"
        values = [0.09, 0.10, 0.11, 0.095, 0.105, 0.10, 0.45, 0.90]
    end = utcnow()
    rows = [
        Observation(
            region_id=args.region_id, zone_id=zone, patrol_id=f"synthetic-{run}", sensor=sensor,
            timestamp=end - timedelta(seconds=5 * (len(values) - 1 - index)),
            position=GeoPoint(lat=27.05, lon=88.26), readings={metric: value},
        ).model_dump(mode="json")
        for index, value in enumerate(values)
    ]
    base = args.api_url.rstrip("/")
    post = Request(f"{base}/observations", data=json.dumps(rows).encode(),
                   headers={"Content-Type": "application/json"}, method="POST")
    query = urlencode({"zone_id": zone})
    try:
        with urlopen(post, timeout=15) as response:
            report = json.load(response)
        if report.get("accepted") != len(rows) or report.get("rejected"):
            parser.exit(1, f"API ingest failed for {zone}: {report}\n")
        url = f"{base}/regions/{quote(args.region_id, safe='')}/anomalies?{query}"
        with urlopen(url, timeout=15) as response:
            events = json.load(response)
    except (URLError, TimeoutError) as exc:
        parser.exit(1, f"Could not complete the drill against {base}: {exc}\n")
    print(f"{len(rows)} synthetic readings sent to {zone}")
    print(f"{metric}: {values}")
    for event in events:
        print(f"{event['method']}  {event['metric']}  score={event['score']:.2f}")
    print(f"Anomalies: {url}")
    if not any(event["metric"] == metric for event in events):
        parser.exit(1, "The API accepted the readings but returned no event for this metric.\n")


if __name__ == "__main__":
    main()
