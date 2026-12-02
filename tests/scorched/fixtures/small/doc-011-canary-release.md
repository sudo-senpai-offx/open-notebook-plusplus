# Canary Release

Route a small percentage of traffic to a new version while most traffic
stays on the old version. Monitor error rates and latency for the
canary cohort. If healthy, increase the rollout; if not, roll back.

## Canary analysis

Compare the canary group against the control group on the same metrics.
A regression that only appears under real load (not in staging) shows up
in the canary before it affects all users.