# Auto Scaling & CloudWatch Dashboard

## Configuration
- Service: ECS Fargate (`cloud-lab1-service`)
- Capacity bounds: `min_capacity = 1`, `max_capacity = 4`
- Scaling policy: Target Tracking on `ECSServiceAverageCPUUtilization` with `target_value = 60.0`
- Cooldowns: `scale_out_cooldown = 60s`, `scale_in_cooldown = 300s`

## Why Target CPU = 60% and How Cooldown Works
- **Target value (60%):** Leaves headroom for sudden request bursts before tasks saturate CPU and latency spikes, while still driving utilization high enough under steady load to scale out.
- **Cooldown period:** Prevents flapping (rapid scale-out/scale-in oscillations) while new tasks are starting/draining or metrics are stabilizing.
- **If cooldown = 0:** Auto Scaling could trigger repeated scale-out actions before newly launched Fargate tasks finish booting and receiving traffic (over-provisioning), or scale back in too quickly after brief dips and then immediately scale out again (thrashing).

## Dashboard Observations & Delays
- Dashboard (`cloud-lab2-dashboard`) tracks:
  1. Running vs Desired task count
  2. CPU utilization (%)
  3. Request count per minute
  4. Latency p95 (s)
  5. HTTP 5xx count
- **Why scale-out takes time after crossing threshold:** CloudWatch evaluates metrics over `60s` periods, Application Auto Scaling evaluates alarm/metric state, and ECS Fargate needs time to provision, pull the image, start the container, and pass ALB health checks.
- **Why scale-in happens well after load drops:** `scale_in_cooldown = 300s` plus conservative target-tracking scale-in logic intentionally delays removing tasks to avoid premature scale-in if traffic rebounds.

## Screenshots
