# Blue-Green Deployment

Run two identical production environments: blue (current) and green
(next version). Route all traffic to blue. When ready, switch the router
to green. If problems appear, switch back to blue instantly.

## Requirements

- Stateless services (or backward-compatible database schema).
- A router that can switch traffic atomically.
- Health checks before and after the switch.

The switch is fast, but the rollback is equally fast — the key safety
property.