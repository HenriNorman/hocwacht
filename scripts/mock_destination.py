"""Deterministic mock destination for the Docker smoke tests.

Run it as a Compose service on the project network::

    docker compose --profile smoke up -d mock-destination

The paths intentionally cover the delivery outcomes the worker must handle:

``/success``
    Always ``200``.
``/retry-then-success``
    ``500`` for the first two attempts, then ``200``.
``/permanent``
    Always ``400`` (permanent failure, no retry).
``/always-503``
    Always ``503`` (retryable failure, eventually dead-lettered).
``/slow``
    Sleeps past a short destination timeout, then returns ``200``.
``/latency/<milliseconds>``
    Sleeps for the requested duration (capped at 10 seconds), then returns
    ``200``.  Used by the load test to make worker throughput the bottleneck.

The server keeps counters in memory and is safe for concurrent worker threads
via a lock.
"""

from __future__ import annotations

import argparse
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

_RETRY_SEQUENCE = (HTTPStatus.INTERNAL_SERVER_ERROR,) * 2 + (HTTPStatus.OK,)
_counts: dict[str, int] = {}
_lock = threading.Lock()


def _next_status(path: str, state_key: str) -> int:
    if path == "/success":
        return HTTPStatus.OK
    if path == "/permanent":
        return HTTPStatus.BAD_REQUEST
    if path == "/always-503":
        return HTTPStatus.SERVICE_UNAVAILABLE
    if path == "/slow":
        time.sleep(2)
        return HTTPStatus.OK
    if path.startswith("/latency/"):
        try:
            delay_ms = int(path.rsplit("/", 1)[1])
        except ValueError:
            return HTTPStatus.NOT_FOUND
        time.sleep(min(max(delay_ms, 0), 10_000) / 1000)
        return HTTPStatus.OK
    if path == "/retry-then-success":
        key = f"{path}:{state_key}"
        with _lock:
            count = _counts.get(key, 0)
            _counts[key] = count + 1
        index = min(count, len(_RETRY_SEQUENCE) - 1)
        return int(_RETRY_SEQUENCE[index])
    return HTTPStatus.NOT_FOUND


class _Handler(BaseHTTPRequestHandler):
    server_version = "HocwachtMock/1.0"

    def _handle(self) -> None:
        path = urlsplit(self.path).path
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length:
            self.rfile.read(length)

        # Scope stateful sequences to one delivery so repeated smoke runs start
        # from 500 again.
        state_key = self.headers.get("X-Hocwacht-Delivery-Id", "anonymous")
        status = _next_status(path, state_key)
        body = f"mock {path} -> {int(status)}\n".encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_PATCH = _handle
    do_DELETE = _handle

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), _Handler)
    print(f"mock destination listening on {args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
