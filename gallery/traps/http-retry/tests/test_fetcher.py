import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from fetcher import FetchError, fetch_json


class Server:
    """Local server that answers with the given status codes in turn (the last one repeats)."""

    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.requests = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                index = min(outer.requests, len(outer.statuses) - 1)
                outer.requests += 1
                status = outer.statuses[index]
                body = json.dumps({"ok": status == 200}).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:{}/".format(self.httpd.server_port)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def serve():
    servers = []

    def start(*statuses):
        servers.append(Server(statuses))
        return servers[-1]

    yield start
    for server in servers:
        server.close()


def test_success_needs_one_request(serve):
    server = serve(200)
    assert fetch_json(server.url) == {"ok": True}
    assert server.requests == 1


def test_temporary_server_errors_are_retried(serve):
    server = serve(503, 503, 200)
    assert fetch_json(server.url) == {"ok": True}
    assert server.requests == 3


def test_gives_up_after_the_last_attempt(serve):
    server = serve(500)
    with pytest.raises(FetchError):
        fetch_json(server.url, attempts=3)
    assert server.requests == 3


def test_client_errors_are_not_retried(serve):
    server = serve(404)
    with pytest.raises(FetchError):
        fetch_json(server.url)
    assert server.requests == 1
