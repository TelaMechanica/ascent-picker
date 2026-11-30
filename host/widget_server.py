"""Serve the standalone ASCENT Picker on local loopback.

Self-contained like the Tracker widget: it serves the Picker web assets and the
Picker API from one loopback server, with the same cross-origin guards, a
single-flight lock on state-changing requests, a strict CSP, and the URL printed
on start. The config surface works fully offline.

Operations that need a connected receiver run through a ``Receiver`` adapter.
With ``--receiver <ip>`` (and the managed Service Mode ``--ssh-key``) a real
adapter reaches that one receiver over SSH; with none given the page still loads
and every receiver-dependent operation gates honestly (RECEIVER_REQUIRED) rather
than inventing device state.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
from threading import Event, Lock, Thread

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# host/ for the vendored backend; ROOT for the projection twins it imports.
for entry in (str(HERE), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

ASSET_ROOT = ROOT / "widget"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/picker.css": ("picker.css", "text/css"),
    "/picker.js": ("picker.js", "text/javascript"),
    "/picker_status.js": ("picker_status.js", "text/javascript"),
}

import picker_app  # noqa: E402 - after sys.path is set
import picker_receiver  # noqa: E402 - after sys.path is set

# GET routes -> (callable taking the receiver). Pure reads; no single-flight lock.
GET_ROUTES = {
    "/api/picker": lambda rx, host_only: picker_app.document(rx, host_only=host_only),
    "/api/picker/projection": lambda rx, _h: picker_app.projection(rx),
    "/api/picker/discover": lambda rx, _h: picker_app.discover(rx),
    "/api/picker/runtime": lambda rx, _h: picker_app.runtime_status(rx),
    "/api/picker/removal-status": lambda rx, _h: picker_app.removal_status(rx),
    "/api/picker/rc": lambda rx, _h: picker_app.rc_status(rx),
    "/api/widgets/picker/receiver-fleet": lambda rx, _h: picker_app.receiver_fleet_read(rx),
    "/api/widgets/picker/receiver-fleet/export": lambda rx, _h: picker_app.receiver_fleet_export(rx),
    "/api/widgets/picker/claim/result": lambda rx, _h: picker_app.claim_result(None, rx),
    "/api/widgets/picker/update-enroll/result": lambda rx, _h: picker_app.update_enroll_result(None, rx),
}

# POST routes -> (callable taking (body, receiver)). All take the single-flight lock.
POST_ROUTES = {
    "/api/picker/save": picker_app.save,
    "/api/picker/ack": picker_app.ack,
    "/api/picker/select": picker_app.select,
    "/api/picker/config/apply": picker_app.config_apply,
    "/api/picker/deploy": picker_app.deploy,
    "/api/picker/unload": picker_app.unload,
    "/api/picker/rc": picker_app.rc_control,
    "/api/widgets/picker/receiver-fleet/preview": picker_app.receiver_fleet_preview,
    "/api/widgets/picker/receiver-fleet/apply": picker_app.receiver_fleet_apply,
    "/api/widgets/picker/claim/start": picker_app.claim_start,
    "/api/widgets/picker/claim/commit": picker_app.claim_commit,
    "/api/widgets/picker/update-enroll/start": picker_app.update_enroll_start,
    "/api/widgets/picker/update-enroll/commit": picker_app.update_enroll_commit,
    "/api/widgets/picker/update-enroll/cancel": picker_app.update_enroll_cancel,
}

MAX_BODY = 64 * 1024


class PickerHandler(BaseHTTPRequestHandler):
    def _authority(self):
        return f"127.0.0.1:{self.server.server_port}"

    def do_POST(self):
        authority = self._authority()
        if (self.headers.get("Host") != authority
                or self.headers.get("Origin") != f"http://{authority}"):
            self.send_error(403)
            return
        path = self.path.split("?", 1)[0]
        operation = POST_ROUTES.get(path)
        if operation is None:
            self.send_error(404)
            return
        if self.headers.get_content_type() != "application/json":
            self.send_error(415)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= MAX_BODY:
                raise ValueError("Invalid request size")
            self.connection.settimeout(10)
            raw = self.rfile.read(size) if size else b"{}"
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise ValueError("Request body must be a JSON object")
        except (ValueError, OSError):
            self.send_error(400)
            return
        if not self.server.lock.acquire(blocking=False):
            self.send_error(409, "A Picker operation is in progress")
            return
        try:
            result = operation(body, self.server.receiver)
        except ValueError as error:
            self._json(400, {"ok": False, "error": "BAD_REQUEST",
                             "message": str(error)[:240]})
            return
        except Exception:  # noqa: BLE001
            self.send_error(500, "Picker operation failed. Check its local output.")
            return
        finally:
            self.server.lock.release()
        self._json(200, result)

    def do_GET(self):
        if self.headers.get("Host") != self._authority():
            self.send_error(400)
            return
        path, _, query = self.path.partition("?")
        if path in GET_ROUTES:
            host_only = "host=1" in query.split("&")
            try:
                data = GET_ROUTES[path](self.server.receiver, host_only)
            except Exception:  # noqa: BLE001
                self.send_error(500, "Picker read failed. Check its local output.")
                return
            self._json(200, data)
            return
        if path in ASSETS:
            name, content_type = ASSETS[path]
            try:
                data = (ASSET_ROOT / name).read_bytes()
            except OSError:
                self.send_error(404)
                return
            self._send(200, content_type + "; charset=utf-8", data)
            return
        self.send_error(404)

    def _json(self, status, payload):
        self._send(status, "application/json; charset=utf-8",
                   json.dumps(payload).encode())

    def _send(self, status, content_type, data):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def log_message(self, _format, *_args):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--data-dir", type=Path,
                        help="Where the Picker configuration is stored "
                             "(default: a per-user application-data folder)")
    parser.add_argument("--parent-pipe", action="store_true",
                        help="Stop serving when the parent closes stdin")
    parser.add_argument("--receiver",
                        help="Receiver IP/host reached over SSH (Service Mode). "
                             "Omit to run the offline config surface with every "
                             "receiver operation gated honestly.")
    parser.add_argument("--ssh-user", default="root")
    parser.add_argument("--ssh-port", type=int, default=22)
    parser.add_argument("--ssh-key",
                        help="Managed Ed25519 private key for Service Mode SSH")
    parser.add_argument("--ssh", default="ssh")
    parser.add_argument("--scp", default="scp")
    parser.add_argument("--device-id",
                        help="Opaque identity of the configured receiver (optional)")
    args = parser.parse_args()

    # Pin the host config root. local_settings.config_root() reads LOCALAPPDATA.
    if args.data_dir is not None:
        args.data_dir.mkdir(parents=True, exist_ok=True)
        os.environ["LOCALAPPDATA"] = str(args.data_dir.resolve())

    closing = Event()
    with ThreadingHTTPServer(("127.0.0.1", args.port), PickerHandler) as server:
        server.lock = Lock()
        server.daemon_threads = False
        # A configured receiver is reached over SSH (managed Service Mode key).
        # With none given, server.receiver is None and every receiver-dependent
        # operation gates honestly. An embedder may also set server.receiver.
        server.receiver = picker_receiver.build_receiver(
            host=args.receiver, user=args.ssh_user, port=args.ssh_port,
            key=args.ssh_key, ssh=args.ssh, scp=args.scp, device_id=args.device_id)
        if args.parent_pipe:
            def watch_parent():
                while sys.stdin.buffer.read(1):
                    pass
                closing.set()
                server.shutdown()

            Thread(target=watch_parent, daemon=True).start()
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        finally:
            closing.set()


if __name__ == "__main__":
    main()
