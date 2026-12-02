# Event Sourcing

Event sourcing stores state changes as a sequence of immutable events,
not as the current state alone. To reconstruct state, replay the events.

## Benefits

- Audit log for free: every change is an event with a timestamp.
- Time travel: reconstruct state at any point in history.
- Debugging: replay events leading to a bug to reproduce it exactly.

## Snapshots

Replaying millions of events is slow. Periodically snapshot the current
state and only replay events after the snapshot. Snapshots can be
regenerated from the event log at any time.