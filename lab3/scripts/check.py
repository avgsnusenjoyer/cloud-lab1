"""Shows what is in the database: rows per sensor for the last N minutes and the delay
between the queue and the database. Uses only the public history API.

  API_BASE_URL=https://... API_KEY=... python scripts/check.py [minutes]
"""

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

api, key = os.environ["API_BASE_URL"].rstrip("/"), os.environ["API_KEY"]
minutes = int(sys.argv[1]) if len(sys.argv) > 1 else 5
end = datetime.now(timezone.utc)
start = end - timedelta(minutes=minutes)
fmt = "%Y-%m-%dT%H:%M:%S.000Z"


def get(url):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"x-api-key": key})))


print(f"{'sensor':<10} {'rows':>6} {'anomalies':>9} {'median lag':>11}")
for sensor in ("temp-001", "hum-001", "light-001", "cam-001"):
    rows, t = [], start
    while t < end:  # the API returns up to 1000 rows, so go in 20 second windows
        t2 = t + timedelta(seconds=20)
        rows += [r for r in get(f"{api}/sensors/{sensor}/history?from={t.strftime(fmt)}&to={t2.strftime(fmt)}&limit=1000")
                 if r["measured_at"] != t2.strftime(fmt)]
        t = t2
    lags = sorted((datetime.fromisoformat(r["processed_at"]) - datetime.fromisoformat(r["received_at"])).total_seconds()
                  for r in rows)
    print(f"{sensor:<10} {len(rows):>6} {sum(r['is_anomaly'] for r in rows):>9} "
          f"{(str(round(lags[len(lags) // 2], 2)) + ' s') if lags else '-':>11}")
