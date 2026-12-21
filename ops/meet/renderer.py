"""Optional one-bot renderer for Attendee edcbb5e WebpageStreamerManager.

The URL in the admission is the worker's private HTTPS upgrade endpoint.
Never navigate to a supplied page. Run only our mounted renderer and feed
its display model through the existing, one-use private relay.
"""
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import re
import ssl
import threading

ROOT = Path("/studio/stage-assets")
URL = r"https://studio-voice\.internal:8443/studio-stage/[a-zA-Z0-9_-]{43}"
ASSETS = {"/stage.html": "text/html", "/p01.png": "image/png", "/team.png": "image/png",
          **{"/"+name+".js": "text/javascript" for name in ("meet_stage", "presence", "stage", "portrait-image")}}


def browser():
    # Both executables, the driver and websockets are in the pinned host image.
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service
    options = webdriver.ChromeOptions()
    for flag in ("--headless=new", "--disable-background-networking", "--disable-component-update",
                 "--disable-sync", "--no-first-run", "--autoplay-policy=no-user-gesture-required"):
        options.add_argument(flag)
    return webdriver.Chrome(service=Service("/usr/local/bin/chromedriver"), options=options)


def connect(url):
    from websockets.sync.client import connect as open_socket
    if not re.fullmatch(URL, url):
        raise ValueError()
    tls = ssl.create_default_context(cafile="/studio/leaf.pem")
    return open_socket(url.replace("https:", "wss:", 1), ssl=tls, open_timeout=5,
                       close_timeout=1, max_size=65536, max_queue=2)


class Renderer:
    """One offer, one feed, one fresh browser. Never attach a new visit to an old offer."""
    def __init__(self):
        self.lock = threading.Lock()
        self.driver = self.stream = self.timer = None

    def close(self):
        if self.timer:
            self.timer.cancel()
        if self.stream:
            with suppress(Exception):
                self.stream.close()
        if self.driver:
            with suppress(Exception):
                self.driver.quit()
        self.timer = self.stream = self.driver = None

    def timeout(self, seconds):
        if self.timer:
            self.timer.cancel()
        self.timer = threading.Timer(seconds, self.expire)
        self.timer.daemon = True
        self.timer.start()

    def expire(self):
        with self.lock:
            if self.timer is threading.current_thread():
                self.close()

    def pump(self, driver, stream):
        try:
            for raw in stream:
                status = driver.execute_script("return studioStage.update(arguments[0])", json.loads(raw))
                if status not in ("waiting", "rendered"):
                    break
                stream.send(status)
        except Exception:
            pass
        finally:
            with self.lock:
                if self.driver is driver:
                    # Keep sending black frames. Abruptly removing a stream
                    # can leave the final picture frozen until bot departure.
                    with suppress(Exception):
                        driver.execute_script("studioStage.end()")
                    with suppress(Exception):
                        stream.close()

    def request(self, route, data):
        with self.lock:
            if route == "/shutdown":
                self.close()
            elif route == "/offer":
                if (self.driver or set(data) != {"type", "sdp"} or data["type"] != "offer"
                        or not isinstance(data["sdp"], str)):
                    raise ValueError()
                self.driver = browser()
                try:
                    self.driver.set_script_timeout(6)
                    self.driver.set_page_load_timeout(5)
                    self.driver.get("http://127.0.0.1:8000/stage.html")
                    answer = self.driver.execute_async_script(
                        "studioStage.answer(arguments[0]).then(arguments[1],()=>arguments[1](null))",data)
                    if not answer or answer.get("type") != "answer":
                        raise ValueError()
                    # Protect an orphaned offer if no start follows.
                    self.timeout(15)
                    return answer
                except Exception:
                    self.close()
                    raise
            elif route == "/start_streaming":
                if not self.driver or self.stream or set(data) != {"url"}:
                    raise ValueError()
                self.stream = connect(data["url"])
                self.timeout(80)
                threading.Thread(target=self.pump, args=(self.driver,self.stream), daemon=True).start()
            elif route == "/keepalive":
                if self.stream:
                    self.timeout(80)
            else:
                raise ValueError()
            return {}


class Handler(BaseHTTPRequestHandler):
    # Only the paired Attendee instance can reach this renderer's internal
    # network. Static assets are available only to our local Chrome process.
    renderer = Renderer()
    ready = False

    def log_message(self, *args):
        pass

    def send(self, content, body):
        self.send_response(200)
        self.send_header("Content-Type", content)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                         "img-src 'self'; media-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Permissions-Policy", "microphone=(), camera=(), display-capture=()")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/ready" and self.client_address[0] == "127.0.0.1" and self.ready:
            return self.send("text/plain", b"ready")
        kind = ASSETS.get(self.path)
        if (re.fullmatch(r"/motion/p(?:0[1-9]|1[0-6])-(?:listening|speaking|articulation)\.webm", self.path)
                or re.fullmatch(r"/clips/[a-z][a-z0-9-]{0,39}\.webm", self.path)):
            kind = "video/webm"
        if self.client_address[0] != "127.0.0.1" or not kind:
            return self.send_error(404)
        path = ROOT / self.path[1:]
        if not path.is_file():
            return self.send_error(404)
        self.send(kind, path.read_bytes())

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
            if self.client_address[0] == "127.0.0.1" or not 0 <= size <= 65536:
                raise ValueError()
            self.connection.settimeout(5)
            payload = json.loads(self.rfile.read(size)) if size else {}
            if not isinstance(payload, dict):
                raise ValueError()
            answer = self.renderer.request(self.path, payload)
        except Exception:
            return self.send_error(400)
        self.send("application/json", json.dumps(answer).encode())


def preflight():
    """Never publish readiness until a fresh sandboxed browser proves this exact mount."""
    driver = browser()
    try:
        driver.set_page_load_timeout(8)
        driver.get("http://127.0.0.1:8000/stage.html")
        if driver.execute_script("""
            const stream=document.querySelector('canvas').captureStream(24);
            const live=stream.getVideoTracks()[0]?.readyState==='live';
            stream.getTracks().forEach(t=>t.stop());
            return live && typeof window.studioStage?.answer==='function' &&
                !!window.RTCPeerConnection && !!window.AudioContext;
        """) is not True:
            raise RuntimeError("Renderer preflight failed.")
    finally:
        driver.quit()


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    with ThreadingHTTPServer(("0.0.0.0", 8000), Handler) as server:
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        preflight()
        Handler.ready = True
        serving.join()
