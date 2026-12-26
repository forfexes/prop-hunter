"""Credential-free loopback performance experiment; never imported by production.

Compare equal HTTP/1.1 workloads with reused sessions and parsed JSON. No
provider traffic, identities, cookies, credentials, proxies or impersonation.
Timing is descriptive only: no performance threshold determines test success.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import platform
import socket
import statistics
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests
from curl_cffi import CurlHttpVersion
from curl_cffi import requests as curl_requests

HOST = "127.0.0.1"
ROUNDS = 3
WARMUPS = 3
HEADERS = {
    "User-Agent": "PropHunter-Loopback-Benchmark/1.0",
    "Accept": "application/json",
    "Accept-Encoding": "identity",
    "Connection": "keep-alive",
}


def payload(rows: int) -> dict:
    return {
        "schema": 1,
        "records": [
            {"id": i, "name": f"synthetic-{i:04d}", "value": i * 2}
            for i in range(rows)
        ],
    }


class FixtureServer(ThreadingHTTPServer):
    def __init__(self, data: bytes, delay: float):
        self.data = data
        self.delay = delay
        self.accepted = 0
        self.served = 0
        self.lock = threading.Lock()
        super().__init__((HOST, 0), Handler)

    def get_request(self):
        sock, addr = super().get_request()
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        with self.lock:
            self.accepted += 1
        return sock, addr

    def counts(self):
        with self.lock:
            return self.accepted, self.served


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/fixture":
            self.send_error(404)
            return
        if self.server.delay:
            time.sleep(self.server.delay)
        with self.server.lock:
            self.server.served += 1
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.server.data)))
        self.end_headers()
        self.wfile.write(self.server.data)


def make_session(client):
    if client == "requests":
        session = requests.Session()
        session.trust_env = False
        return session
    if client == "curl_cffi":
        return curl_requests.Session(
            trust_env=False, http_version=CurlHttpVersion.V1_1,
        )
    raise ValueError(client)


def trial(server, client, expected, count):
    url = f"http://{HOST}:{server.server_port}/fixture"
    before_conn, before_served = server.counts()

    def get_and_validate(session):
        options = {"accept_encoding": "identity"} if client == "curl_cffi" else {}
        response = session.get(
            url, headers=HEADERS, timeout=3, allow_redirects=False, **options
        )
        if response.status_code != 200 or response.content != server.data:
            raise AssertionError(f"{client}: status or exact bytes differ")
        if response.headers.get("content-type") != "application/json":
            raise AssertionError(f"{client}: unexpected content type")
        if response.json() != expected:
            raise AssertionError(f"{client}: parsed JSON differs")

    with make_session(client) as session:
        for _ in range(WARMUPS):
            get_and_validate(session)
        started = time.perf_counter()
        for _ in range(count):
            get_and_validate(session)
        elapsed = time.perf_counter() - started

    connections, served = server.counts()
    if connections - before_conn != 1:
        raise AssertionError(f"{client}: session did not reuse one connection")
    if served - before_served != count + WARMUPS:
        raise AssertionError(f"{client}: HTTP request count mismatch")
    return elapsed * 1000 / count


def scenario(name, rows, count, delay):
    expected = payload(rows)
    data = json.dumps(expected, separators=(",", ":"), ensure_ascii=True).encode()
    server = FixtureServer(data, delay)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    values = {"requests": [], "curl_cffi": []}
    try:
        # Alternate order to reduce systematic warm CPU/cache bias.
        for index in range(ROUNDS):
            order = list(values)
            if index % 2:
                order.reverse()
            for client in order:
                values[client].append(trial(server, client, expected, count))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    medians = {client: statistics.median(rounds) for client, rounds in values.items()}
    result = {
        "scenario": name,
        "payload_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "server_delay_ms": delay * 1000,
        "timed_requests_per_round": count,
        "warmup_requests_per_round": WARMUPS,
        "rounds_per_client": ROUNDS,
        "connections_per_round": 1,
        "server_total_requests": server.counts()[1],
        "round_mean_ms_per_request": {
            client: [round(v, 4) for v in rounds] for client, rounds in values.items()
        },
        "median_of_round_means_ms_per_request": {
            client: round(value, 4) for client, value in medians.items()
        },
        "requests_over_curl_time_ratio": round(medians["requests"] / medians["curl_cffi"], 3),
    }
    print("LOOPBACK_HTTP_BENCHMARK " + json.dumps(result, sort_keys=True), flush=True)


def main():
    print("LOOPBACK_HTTP_BENCHMARK_ENV " + json.dumps({
        "python": platform.python_version(),
        "platform": platform.platform(),
        "requests": importlib.metadata.version("requests"),
        "curl_cffi": importlib.metadata.version("curl_cffi"),
        "protocol": "HTTP/1.1",
        "scope": "localhost only, no TLS/DNS/Internet/browser",
    }, sort_keys=True), flush=True)
    scenario("small_json", 12, 80, 0)
    scenario("large_json", 700, 80, 0)
    scenario("30ms_server_delay", 12, 24, 0.030)
    print("LOOPBACK_HTTP_BENCHMARK_VALIDATED", flush=True)


if __name__ == "__main__":
    main()
