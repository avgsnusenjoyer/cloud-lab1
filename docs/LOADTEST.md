# Load Testing Report (k6)

## Command & Parameters
- Command: `k6 run loadtest/script.js`
- Target URL: `http://cloud-lab1-alb-1434078913.eu-north-1.elb.amazonaws.com`
- Workload profile: write-light / read-heavy (1 `POST /items` followed by 9 loop iterations of `GET /items` and `GET /items/<id>` with `1s` sleep)
- Stages (10 minutes total):
  1. Ramp-up: `3m` -> `20` VUs
  2. Steady state: `5m` at `20` VUs
  3. Ramp-down: `2m` -> `0` VUs

## Summary Results
- Total requests (`http_reqs`): `9082` (`~15.09 req/s`)
- Checks passed: `99.98%` (`9081 / 9082`)
- HTTP failed rate (`http_req_failed`): `47.37%` (`4303 / 9082`, including `404` responses on single-item lookups)
- Latency:
  - `p50` (`med`): `187.75 ms`
  - `p95`: `1.88 s`
  - `max`: `3.74 s`
  - `p99`: not emitted by default k6 summary output (can be enabled via `--summary-trend-stats="min,avg,med,p(90),p(95),p(99),max"`)