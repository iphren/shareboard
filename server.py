#!/usr/bin/env python3
"""Shareboard: a tiny web app for copying text between your devices."""
import argparse
import json
import os
import ssl
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAX_BODY = 1024 * 1024  # 1 MiB per text save
MAX_IMAGE = 20 * 1024 * 1024
MAX_IMAGES = 50
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
HEARTBEAT = 15  # seconds between pings on an idle event stream


def image_extension(data):
    """Identify an image by its first bytes. SVG is left out as it can run scripts."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def write_file(path, data):
    # Write to a temp file then rename, so a crash never leaves half a file.
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(path) + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, str(path))


class Store:
    """The shared text and images, saved as plain files."""

    def __init__(self, path):
        self.path = Path(path)
        self.changed = threading.Condition()
        # Starts from the clock so versions keep increasing across restarts.
        self.version = int(time.time() * 1000)
        try:
            self.text = self.path.read_bytes().decode("utf-8")
        except FileNotFoundError:
            self.text = ""
        self.image_dir = self.path.parent / "images"
        # Names start with a timestamp, so reverse order is newest first.
        self.images = sorted(
            (p.name for p in self.image_dir.glob("*") if p.suffix[1:] in IMAGE_TYPES),
            reverse=True,
        )

    def _state(self):
        return {"version": self.version, "text": self.text, "images": list(self.images)}

    def _bump(self):
        self.version += 1
        self.changed.notify_all()
        return self.version

    def get(self):
        with self.changed:
            return self._state()

    def wait(self, seen, timeout):
        """Block until the version differs from `seen`, or the timeout passes."""
        with self.changed:
            self.changed.wait_for(lambda: self.version != seen, timeout)
            return self._state()

    def set(self, text):
        data = text.encode("utf-8")
        with self.changed:
            write_file(self.path, data)
            self.text = text
            return self._bump()

    def add_image(self, data, extension):
        """Save an image and return its name, or None if there's no room."""
        with self.changed:
            if len(self.images) >= MAX_IMAGES:
                return None
            name = "{:013d}-{}.{}".format(int(time.time() * 1000), uuid.uuid4().hex, extension)
            write_file(self.image_dir / name, data)
            self.images.insert(0, name)
            self._bump()
            return name

    def read_image(self, name):
        # Only names in our list are opened, so a request can't reach other files.
        with self.changed:
            if name not in self.images:
                return None
            return (self.image_dir / name).read_bytes()

    def delete_image(self, name):
        with self.changed:
            if name not in self.images:
                return False
            (self.image_dir / name).unlink()
            self.images.remove(name)
            self._bump()
            return True


class Server(ThreadingHTTPServer):
    tls = None  # an SSLContext when serving HTTPS

    def finish_request(self, request, client_address):
        if self.tls is None:
            return super().finish_request(request, client_address)
        # Handshake here, in the request's own thread, so a slow client can't block others.
        request.settimeout(Handler.timeout)
        try:
            secure = self.tls.wrap_socket(request, server_side=True)
        except OSError:
            return  # not HTTPS, or the client doesn't trust the certificate
        with secure:
            super().finish_request(secure, client_address)


class Handler(BaseHTTPRequestHandler):
    timeout = 30  # drop stalled connections

    def _send(self, status, body=b"", content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, data):
        self._send(status, json.dumps(data).encode("utf-8"))

    def do_GET(self):
        if self.path == "/":
            page = (ROOT / "index.html").read_bytes()
            self._send(HTTPStatus.OK, page, "text/html; charset=utf-8")
        elif self.path == "/ca.crt" and (self.server.tls_dir / "ca.crt").is_file():
            # The public certificate devices install to trust this server.
            self._send(HTTPStatus.OK, (self.server.tls_dir / "ca.crt").read_bytes(), "application/x-x509-ca-cert")
        elif self.path == "/api/text":
            self._json(HTTPStatus.OK, {"text": self.server.store.get()["text"]})
        elif self.path == "/api/events":
            self._stream()
        elif self.path.startswith("/api/images/"):
            name = self.path[len("/api/images/"):]
            data = self.server.store.read_image(name)
            if data is None:
                return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            self._send(HTTPStatus.OK, data, IMAGE_TYPES[name.rsplit(".", 1)[1]])
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _stream(self):
        """Push the text to this client now and whenever it changes (Server-Sent Events)."""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        seen = None
        try:
            self.wfile.write(b"retry: 1000\n\n")
            while True:
                state = self.server.store.wait(seen, HEARTBEAT)
                if state["version"] == seen:
                    self.wfile.write(b"event: ping\ndata:\n\n")
                else:
                    self.wfile.write("data: {}\n\n".format(json.dumps(state)).encode("utf-8"))
                    seen = state["version"]
        except OSError:
            pass  # the client went away

    def _body(self, limit):
        """Read the request body, or send an error and return None."""
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if length < 0:
            self._json(HTTPStatus.LENGTH_REQUIRED, {"error": "length required"})
        elif length > limit:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "too large"})
        else:
            return self.rfile.read(length)
        return None

    def do_PUT(self):
        if self.path != "/api/text":
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        # Requiring JSON stops other websites from writing here via your browser.
        if self.headers.get_content_type() != "application/json":
            return self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "send JSON"})
        body = self._body(MAX_BODY)
        if body is None:
            return
        try:
            text = json.loads(body.decode("utf-8"))["text"]
            if not isinstance(text, str):
                raise ValueError
            text.encode("utf-8")  # reject unpaired surrogates
        except (ValueError, KeyError, TypeError):
            return self._json(HTTPStatus.BAD_REQUEST, {"error": "no text"})
        version = self.server.store.set(text)
        self._json(HTTPStatus.OK, {"version": version})

    def do_POST(self):
        if self.path != "/api/images":
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        # As with text, an image content type can't be sent by other websites.
        if self.headers.get_content_maintype() != "image":
            return self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "send an image"})
        body = self._body(MAX_IMAGE)
        if body is None:
            return
        extension = image_extension(body)
        if extension is None:
            return self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "use PNG, JPEG, GIF or WebP"})
        name = self.server.store.add_image(body, extension)
        if name is None:
            return self._json(HTTPStatus.CONFLICT, {"error": "image limit reached, delete some first"})
        self._json(HTTPStatus.CREATED, {"name": name})

    def do_DELETE(self):
        prefix = "/api/images/"
        if self.path.startswith(prefix) and self.server.store.delete_image(self.path[len(prefix):]):
            self._json(HTTPStatus.OK, {"ok": True})
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def log_request(self, code="-", size="-"):
        pass  # a save per keystroke is too noisy; only errors are worth logging


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="0.0.0.0", help="address to listen on")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", default=str(ROOT / "data" / "shared.txt"))
    args = parser.parse_args()

    server = Server((args.host, args.port), Handler)
    server.store = Store(args.data)
    # HTTPS is used when make-cert.sh has put a certificate next to the data.
    server.tls_dir = server.store.path.parent / "tls"
    cert, key = server.tls_dir / "server.crt", server.tls_dir / "server.key"
    if cert.exists():
        server.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.tls.load_cert_chain(str(cert), str(key))
    scheme = "https" if server.tls else "http"
    print("Shareboard listening on {}://{}:{}".format(scheme, args.host, args.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
