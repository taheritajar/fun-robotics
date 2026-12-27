#!/usr/bin/env python3
"""DiddyBorg controller with Picamera2 and expiring motor commands."""
import argparse
import datetime
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

# Original nominal battery and motor voltages; confirm on your own hardware.
MAX_POWER = min(1.0, 6.0 / (1.2 * 10))
LEASE_SECONDS = 0.65
IMAGE_SIZE = (240, 180)
FRAME_RATE = 10


def motor_outputs(left, right):
    """Motor A drives the left wheels and B the right. Positive is forward on both."""
    return left * MAX_POWER, right * MAX_POWER


class Drive:
    def __init__(self, board):
        self.board = board
        self.lock = threading.Lock()
        self.closed = threading.Event()
        self.speed = (0.0, 0.0)
        self.deadline = 0.0
        self.error = None
        self.voltage = None
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def set(self, left, right):
        with self.lock:
            if self.closed.is_set():
                raise RuntimeError("Controller is shutting down")
            if self.board is None:
                raise RuntimeError("Camera-only mode: motors disabled")
            if self.error:
                raise RuntimeError(self.error)
            self.speed = (left, right)
            self.deadline = time.monotonic() + LEASE_SECONDS

    def stop(self):
        with self.lock:
            self.speed = (0.0, 0.0)
            self.deadline = 0.0
            if self.board and not self.closed.is_set():
                self.board.stop()

    def loop(self):
        moving = False
        next_read = 0.0
        while not self.closed.wait(0.05):
            with self.lock:
                if not self.board or self.error:
                    continue
                try:
                    if time.monotonic() < self.deadline and any(self.speed):
                        self.board.set_motors(*motor_outputs(*self.speed))
                        moving = True
                    elif moving:
                        self.board.stop()
                        self.speed = (0.0, 0.0)
                        moving = False
                    elif time.monotonic() >= next_read:
                        # Only poll while stopped so reads cannot delay motor refreshes.
                        self.voltage = self.board.voltage()
                        next_read = time.monotonic() + 5
                except Exception as exc:
                    self.voltage = None
                    self.error = f"Motor communication error: {exc}"
                    self.speed = (0.0, 0.0)
                    self.deadline = 0.0
                    print(self.error, flush=True)
                    try:
                        self.board.stop()
                    except Exception:
                        pass
                    # Hardware failsafe remains enabled and receives no further commands.

    def close(self):
        self.closed.set()
        self.thread.join()
        if self.board:
            self.board.close()


class Camera:
    def __init__(self, flip=True):
        # Imports are delayed so the module can be tested without Raspberry Pi libraries.
        import cv2
        from picamera2 import Picamera2
        self.cv2 = cv2
        self.camera = Picamera2()
        self.frame = None
        self.lock = threading.Lock()
        self.closed = threading.Event()
        try:
            config = self.camera.create_video_configuration(
                main={"size": IMAGE_SIZE, "format": "RGB888"},
                controls={"FrameRate": FRAME_RATE},
            )
            self.camera.configure(config)
            self.camera.start()
        except BaseException:
            self.camera.close()
            raise
        self.flip = flip
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def loop(self):
        while not self.closed.is_set():
            try:
                image = self.camera.capture_array("main")
                if self.flip:
                    image = self.cv2.flip(image, -1)
                ok, jpeg = self.cv2.imencode(".jpg", image)
                if ok:
                    with self.lock:
                        self.frame = jpeg.tobytes()
            except Exception as exc:
                if not self.closed.is_set():
                    print(f"Camera error: {exc}", flush=True)
                    with self.lock:
                        self.frame = None
                return

    def latest(self):
        with self.lock:
            return self.frame

    def close(self):
        self.closed.set()
        try:
            self.camera.stop()
        finally:
            self.thread.join(timeout=3)
            if not self.thread.is_alive():
                self.camera.close()


WEB_DIR = Path(__file__).resolve().parent / "web"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/hold": ("index.html", "text/html"),
    "/touch": ("index.html", "text/html"),
    "/stream": ("stream.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/camera.js": ("camera.js", "text/javascript"),
    "/controls.js": ("controls.js", "text/javascript"),
}


class WebServer(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(2)
        super().setup()

    def send(self, content, content_type="text/plain; charset=utf-8", status=200):
        if isinstance(content, str):
            content = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        path = urlsplit(self.path).path
        drive = self.server.drive
        if path in ASSETS:
            content, mime = self.server.assets[path]
            self.send(content, mime + "; charset=utf-8")
        elif path == "/battery":
            voltage = drive.voltage
            self.send(f"Battery: {voltage:.2f} V" if voltage is not None else "")
        elif path == "/cam.jpg":
            frame = self.server.camera.latest()
            if frame:
                self.send(frame, "image/jpeg")
            else:
                self.send("Camera frame unavailable", status=503)
        elif path == "/off":
            try:
                drive.stop()
                self.send("Stopped")
            except Exception as exc:
                self.send(f"Motor stop error: {exc}", status=503)
        elif path.startswith("/set/"):
            try:
                _, _, left, right = path.split("/")
                left, right = float(left), float(right)
                if not all(map(math.isfinite, (left, right))):
                    raise ValueError("Non-finite speed")
                left, right = (max(-1.0, min(1.0, n)) for n in (left, right))
            except ValueError:
                try:
                    drive.stop()
                except Exception:
                    pass
                self.send("Invalid speed; stopped", status=400)
                return
            try:
                # HTTP movement requests are short-lived; the page renews them.
                drive.set(left, right)
                self.send(f"Speeds: {left:.0%}, {right:.0%}")
            except Exception as exc:
                self.send(str(exc), status=503)
        elif path == "/photo":
            frame = self.server.camera.latest()
            if not frame:
                self.send("Camera frame unavailable", status=503)
                return
            try:
                name = datetime.datetime.now().strftime("Photo_%Y%m%d_%H%M%S_%f.jpg")
                file = self.server.photo_dir / name
                file.write_bytes(frame)
                self.send(f"Saved: {file}")
            except OSError as exc:
                self.send(f"Photo save failed: {exc}", status=500)
        else:
            self.send("Not found", status=404)

    def log_message(self, fmt, *args):
        # Avoid logging every frame and motor heartbeat.
        if self.path.split("?")[0] not in ("/cam.jpg", "/off", "/battery") and not self.path.startswith("/set/"):
            super().log_message(fmt, *args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--bus", type=int, default=1)
    parser.add_argument("--address", type=lambda val: int(val, 0), default=0x15)
    parser.add_argument("--photo-dir", type=Path, default=Path.home() / "diddyborg-photos")
    parser.add_argument("--no-flip", action="store_true", help="Do not rotate the camera image 180 degrees")
    parser.add_argument("--camera-only", action="store_true", help="Test the camera without motor hardware")
    args = parser.parse_args()
    args.photo_dir.mkdir(parents=True, exist_ok=True)
    drive = camera = server = None
    board = None
    try:
        if not args.camera_only:
            from thunderborg import ThunderBorg
            board = ThunderBorg(args.bus, args.address)
            print(f"ThunderBorg verified at 0x{args.address:02x}")
        drive = Drive(board)
        camera = Camera(flip=not args.no_flip)
        server = ThreadingHTTPServer((args.host, args.port), WebServer)
        server.assets = {
            route: ((WEB_DIR / name).read_bytes(), mime)
            for route, (name, mime) in ASSETS.items()
        }
        server.drive, server.camera, server.photo_dir = drive, camera, args.photo_dir
        print(f"Listening on http://{args.host}:{args.port}", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        if server:
            server.server_close()
        try:
            if drive:
                drive.close()
            elif board:
                board.close()
        finally:
            if camera:
                camera.close()


if __name__ == "__main__":
    main()
