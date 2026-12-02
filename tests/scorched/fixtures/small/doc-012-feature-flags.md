# Feature Flags

Feature flags wrap new code in a conditional so it can be turned on or
off without deploying. Decouples deployment from release.

## Types

- Release flags: hide incomplete features until they are ready.
- Operational flags: toggle expensive features during incidents.
- Permission flags: enable features for specific users or cohorts.

## Lifecycle

Remove flags after the feature is stable. A codebase full of stale flags
becomes hard to reason about.