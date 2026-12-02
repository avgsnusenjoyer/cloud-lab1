mkdir -p docs
cat << 'EOF' > docs/CACHE.md
# Caching Report (Redis Cache-Aside)

## Architecture
- Cache store: Redis (`redis:7-alpine`) running in a separate ECS Fargate service (`cloud-lab2-redis-service`) discovered via AWS Cloud Map private DNS (`redis.local:6379`).
- Pattern: **cache-aside** on `GET /items` with `TTL = 45s` (`X-Cache: HIT` / `X-Cache: MISS`).
- Why not in-process memory with multiple instances: each ECS task would maintain an isolated cache, leading to inconsistent responses across tasks, duplicate DB reads on misses per task, and higher RAM usage inside API tasks.

## Comparison: Without Cache vs With Cache (10m k6 Load Test)
| Metric | Without Cache | With Cache (TTL 45s) |
| :--- | :--- | :--- |
| Latency `p50` (`med`) | `187.75 ms` | `211.83 ms` |
| Latency `p95` | `1.88 s` | `1.04 s` |
| Max latency | `3.74 s` | `2.86 s` |
| Throughput (`http_reqs`) | `9,082` (`~15.09 req/s`) | `10,431` (`~17.17 req/s`) |
| HTTP failed rate | `47.37%` (`4,303 / 9,082`) | `0.01%` (`2 / 10,431`) |
| DB load (`GET /items`) | Every `GET /items` hits PostgreSQL | Hits PostgreSQL only on `MISS` (roughly every 45s) |
| Cache hit ratio | `0%` | High (`~90%+` of `GET /items` over 600s with 45s TTL) |

## Stale Data After Writes & How to Reduce It
- Because `POST /items` writes directly to PostgreSQL without invalidating `items:all:v1`, clients can observe stale list results for up to **45 seconds** (`CACHE_TTL_SECONDS = 45`).
- How to reduce staleness:
  1. Lower `CACHE_TTL_SECONDS` (e.g., to `10–15s`) if slightly higher DB load is acceptable.
  2. Invalidate/delete the `items:all:v1` key (or update it) right after a successful `POST` / `PUT` / `PATCH` / `DELETE` operation.
EOF