"""Disposable, read-only zkSYS RPC fixture. Only its parent pipe can change the query plan."""
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import selectors
import socket
from socketserver import TCPServer
import sqlite3
import sys
import time


# The bad revision uses an exclusive upper bound for an inclusive block lookup.
_SCAN = "DROP INDEX IF EXISTS by_height"
_INDEX = "CREATE UNIQUE INDEX IF NOT EXISTS by_height ON blocks(height)"
_LOOKUP = "SELECT digest FROM blocks WHERE height=?"
RELEASES = {
    "baseline": (_SCAN, _LOOKUP),
    "stale": (_INDEX, "SELECT digest FROM blocks WHERE height=max(0,?-1)"),
    "indexed": (_INDEX, _LOOKUP),
}


def digest(release):
    """Pin both the server implementation and the exact DDL and query it will run."""
    return sha256(Path(__file__).read_bytes() + json.dumps(RELEASES[release]).encode()).hexdigest()


def install(db, release):
    ddl, query = RELEASES[release]
    db.execute(ddl)
    return query


class Server(TCPServer):
    # Rebind the same loopback port after a restart without HTTPServer's DNS lookup.
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 2

    def log_message(self, *args):
        pass

    def do_POST(self):
        node = self.server
        if self.path not in ("/", "/canary") or (self.path == "/" and not node.serving):
            return self.send_error(503)
        steps = 0

        def count():
            nonlocal steps
            steps += 1
            return steps > 100_000

        try:
            size = int(self.headers["Content-Length"] or 0)
            if not 1 <= size <= 512:
                return self.send_error(400)
            data = json.loads(self.rfile.read(size))
            if data["jsonrpc"] != "2.0" or type(data["id"]) is not int:
                return self.send_error(400)
            if data["method"] == "eth_getBlockByNumber":
                number, full = data["params"]
                height = int(number, 16)
                if full is not False or not 0 <= height <= node.height:
                    return self.send_error(400)
                node.db.set_progress_handler(count, 1)
                try:
                    block, = node.db.execute(node.query, (height,)).fetchone()
                finally:
                    node.db.set_progress_handler(None, 0)
                result = dict(number=hex(height), hash="0x"+block, timestamp=hex(node.timestamp))
            else:
                result = {"eth_chainId": hex(node.chain), "eth_blockNumber": hex(node.height),
                          "net_peerCount": hex(8), "web3_clientVersion": node.version}[data["method"]]
            body = json.dumps(dict(jsonrpc="2.0", id=data["id"], result=result)).encode()
        except (KeyError, ValueError, TypeError, RecursionError):
            return self.send_error(400)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-SQLite-Steps", str(steps))
        self.send_header("X-SQLite-Bytes", str(node.active_bytes))
        self.end_headers()
        self.wfile.write(body)


def serve(chain, height, port):
    # One request stream at a time. A drain acknowledgment is possible only
    # after the preceding connection has finished and its last reply was sent.
    if chain != 57057 or not 1 <= height <= 4095:
        raise ValueError("Use the bounded zkSYS fixture.")
    with socket.socket(fileno=0) as parent, Server(("127.0.0.1", port), Handler) as node:
        node.db = sqlite3.connect(":memory:")
        node.chain, node.height, node.timestamp = chain, height, int(time.time())
        node.db.execute("CREATE TABLE blocks(height INTEGER, digest TEXT)")
        node.db.executemany("INSERT INTO blocks VALUES(?,?)", (
            (n, sha256(f"zkSYS-{chain}-{n}".encode()).hexdigest()) for n in range(height+1)))
        node.serving = False
        with selectors.DefaultSelector() as events:
            events.register(node, selectors.EVENT_READ)
            events.register(parent, selectors.EVENT_READ)
            parent.sendall(str(node.server_address[1]).encode()+b"\n")
            while ready := events.select(timeout=20):
                for key, _ in ready:
                    if key.fileobj is node:
                        node.handle_request()
                        continue
                    command = parent.recv(1)
                    if not command:
                        node.db.close()
                        return
                    if command == b"D":
                        node.serving = False
                    elif command == b"S" and hasattr(node, "query"):
                        node.serving = True
                    elif not node.serving and command in (b"B", b"F", b"I"):
                        release = {b"B": "baseline", b"F": "stale", b"I": "indexed"}[command]
                        node.query = install(node.db, release)
                        node.version = digest(release)
                        used = node.db.execute("PRAGMA page_count").fetchone()[0]
                        free = node.db.execute("PRAGMA freelist_count").fetchone()[0]
                        node.active_bytes = (used-free)*node.db.execute("PRAGMA page_size").fetchone()[0]
                    else:
                        raise RuntimeError("Unexpected testnet fixture command.")
                    parent.sendall(b"ok\n")


if __name__ == "__main__":
    serve(*map(int, sys.argv[1:]))
