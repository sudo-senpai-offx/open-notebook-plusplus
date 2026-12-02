# Non-Blocking I/O

Non-blocking I/O returns immediately if data isn't available, rather than blocking the thread. Combined with epoll/kqueue, enables high-concurrency servers (Node.js, Netty, Go).
