# Deadline Propagation

Propagate request deadlines (context.Context, timeout headers) downstream so services stop work when the client has given up. Without deadline propagation, services waste resources on abandoned requests.
