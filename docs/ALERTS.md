# CloudWatch Alerts & SNS Notifications

## Alert Rule & Rationale
- Alarm: `cloud-lab2-high-cpu-alarm`
- Condition: `AWS/ECS` `CPUUtilization > 70%` for `2` consecutive `60s` evaluation periods (`2` minutes total).
- Notification channel: SNS topic (`cloud-lab2-alerts-topic`) -> Email subscription.
- Rationale: `70%` for `2` minutes filters out single-minute spikes while alerting early enough during sustained overload before task saturation degrades user experience.

## Reaction Time & Assessment
- Time from start of steady load to first (`ALARM`) email: <!-- fill exact minutes/seconds from test start to email timestamp -->
- Second (`OK`) email received after load dropped and CPU recovered below threshold.
- Assessment: For a lab/standard web service, a ~2–3 minute detection window is reasonable and avoids false alarms on brief bursts, though latency-based or multi-signal alerts can be added for stricter SLOs.

## Email Screenshots
- Attach screenshot of the `ALARM` email and the `OK` recovery email.