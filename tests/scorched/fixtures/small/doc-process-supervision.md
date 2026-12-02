# Process Supervision

A supervisor restarts child processes when they crash. Erlang/OTP popularized this model: let processes fail, isolate failures, and restart to a known-good state. Supervision trees form hierarchies.
