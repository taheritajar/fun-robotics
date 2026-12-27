#!/usr/bin/env python3
"""Fun-Robotics controller with Picamera2 and expiring motor commands."""
import argparse
import datetime
import errno
import math
import os
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

VERSION = "1.1.2"
MAX_POWER = 0.50  # Default duty cycle until the per-channel load is verified.
LEASE_SECONDS = 0.65
IMAGE_SIZE = (240, 180)
FRAME_RATE = 30
LOW_LIGHT_FPS = 15
EXPOSURE_EV = 1.0  # Raise the auto-exposure target by one stop.


def motor_outputs(left, right, max_power=MAX_POWER):
    """Motor A drives the left wheels and B the right. Positive is forward on both."""
    return left * max_power, right * max_power


class Drive:
    def __init__(self, board, max_power=MAX_POWER):
        self.max_power = max_power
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

    def stop(self, *, shutdown=False):
        with self.lock:
            if self.closed.is_set():
                return False
            if shutdown:
                self.closed.set()
            self.speed = (0.0, 0.0)
            self.deadline = 0.0
            if self.board:
                self.board.stop()
            return True

    def loop(self):
        moving = False
        next_read = 0.0
        while not self.closed.wait(0.05):
            with self.lock:
                if not self.board or self.error:
                    continue
                try:
                    if time.monotonic() < self.deadline and any(self.speed):
                        self.board.set_motors(*motor_outputs(*self.speed, self.max_power))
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
        self.lock = threading.Condition()
        self.closed = threading.Event()
        try:
            # The IMX219's 640x480 mode crops the centre. Downscale its
            # full-field binned mode instead, keeping the MJPEG size unchanged.
            options = {}
            if self.camera.camera_properties.get("Model", "").lower() == "imx219":
                options["raw"] = {"size": (1640, 1232)}
            config = self.camera.create_video_configuration(
                main={"size": IMAGE_SIZE, "format": "RGB888"},
                controls={
                    "AeEnable": True,
                    "ExposureValue": EXPOSURE_EV,
                    # Allow longer exposures in dim rooms (microseconds per frame).
                    "FrameDurationLimits": (1_000_000 // FRAME_RATE, 1_000_000 // LOW_LIGHT_FPS),
                },
                **options,
            )
            self.camera.configure(config)
            self.camera.start()
            print("Camera crop (x, y, width, height):",
                  self.camera.capture_metadata().get("ScalerCrop"), flush=True)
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
                ok, jpeg = self.cv2.imencode(".jpg", image, [self.cv2.IMWRITE_JPEG_QUALITY, 80])
                if ok:
                    with self.lock:
                        self.frame = jpeg.tobytes()
                        self.lock.notify_all()
            except Exception as exc:
                if not self.closed.is_set():
                    print(f"Camera error: {exc}", flush=True)
                    with self.lock:
                        self.frame = None
                        self.lock.notify_all()
                return

    def next_frame(self, previous):
        # Each viewer skips frames captured while its last write was blocked.
        with self.lock:
            self.lock.wait_for(
                lambda: self.frame is not previous or self.closed.is_set(), timeout=2
            )
            if self.closed.is_set() or self.frame is previous:
                return None
            return self.frame

    def latest(self):
        with self.lock:
            return self.frame

    def close(self):
        self.closed.set()
        with self.lock:
            self.lock.notify_all()
        try:
            self.camera.stop()
        finally:
            self.thread.join(timeout=3)
            if not self.thread.is_alive():
                self.camera.close()


WEB_DIR = Path(__file__).resolve().parent / "web"


def running_version():
    try:
        revision = subprocess.check_output(
            ["git", "describe", "--always", "--dirty", "--exclude", "*"],
            cwd=WEB_DIR.parent, stderr=subprocess.DEVNULL, text=True, timeout=3,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return VERSION
    return f"{VERSION} ({revision})"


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

    def stream_camera(self):
        try:
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            frame = None
            while True:
                frame = self.server.camera.next_frame(frame)
                if frame is None:
                    return
                header = (f"--frame\r\nContent-Type: image/jpeg\r\n"
                          f"Content-Length: {len(frame)}\r\n\r\n")
                self.wfile.write(header.encode("ascii") + frame + b"\r\n")
        except (ConnectionError, TimeoutError):
            return  # Viewer disconnected or stopped reading.

    def do_POST(self):
        if self.path != "/restart":
            return self.send("Not found", status=404)
        if self.headers.get("X-Fun-Robotics-Instance") != self.server.instance:
            return self.send("Reload the controls before restarting", status=403)

        drive = self.server.drive
        try:
            if not drive.stop(shutdown=True):
                return self.send("Already stopping", status=409)
        except Exception as exc:
            return self.send(f"Stop failed: {exc}. Check the robot.", status=503)
        try:
            self.send("Restarting", status=202)
        finally:
            self.server.restart = True
            self.server.shutdown()

    def do_GET(self):
        path = urlsplit(self.path).path
        drive = self.server.drive
        if path in ASSETS:
            content, mime = self.server.assets[path]
            self.send(content, mime + "; charset=utf-8")
        elif path == "/instance":
            self.send(self.server.instance)
        elif path == "/battery":
            voltage = drive.voltage
            self.send(f"Battery: {voltage:.2f} V" if voltage is not None else "")
        elif path == "/camera.mjpg":
            self.stream_camera()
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
        # A timeout or malformed request can be logged before parsing the path.
        path = getattr(self, "path", "").partition("?")[0]
        if path not in ("/cam.jpg", "/off", "/battery") and not path.startswith("/set/"):
            super().log_message(fmt, *args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    version = running_version()
    parser.add_argument("--version", action="version", version=version)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--bus", type=int, default=1)
    parser.add_argument("--address", type=lambda val: int(val, 0), default=0x15)
    parser.add_argument("--photo-dir", type=Path, default=Path.home() / "diddyborg-photos")
    parser.add_argument("--no-flip", action="store_true", help="Do not rotate the camera image 180 degrees")
    parser.add_argument("--camera-only", action="store_true", help="Test the camera without motor hardware")
    parser.add_argument("--max-power", type=float, default=MAX_POWER * 100,
                        help="Maximum motor PWM percentage (default 50)")
    args = parser.parse_args()
    if not 0 < args.max_power <= 100:
        parser.error("--max-power must be greater than 0 and at most 100")
    args.photo_dir.mkdir(parents=True, exist_ok=True)
    drive = camera = server = None
    board = None
    try:
        # Reserve the port before a duplicate launch can reset the motor board.
        try:
            server = ThreadingHTTPServer((args.host, args.port), WebServer)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
            raise SystemExit(
                f"Port {args.port} is busy. Check for an existing Fun-Robotics window or desktop autostart."
            ) from None
        server.restart = False
        try:
            camera = Camera(flip=not args.no_flip)
        except RuntimeError as exc:
            if "device or resource busy" not in str(exc.__cause__ or exc).lower():
                raise
            raise SystemExit(
                "Camera busy. Identify the owner with: sudo fuser -v /dev/video* /dev/media*"
            ) from None
        if not args.camera_only:
            from thunderborg import ThunderBorg
            board = ThunderBorg(args.bus, args.address)
            print(f"ThunderBorg verified at 0x{args.address:02x}")
        drive = Drive(board, args.max_power / 100)
        server.instance = secrets.token_hex(16)
        server.assets = {
            route: ((WEB_DIR / name).read_bytes(), mime)
            for route, (name, mime) in ASSETS.items()
        }
        for route in ("/", "/hold", "/touch"):
            page, mime = server.assets[route]
            page = page.replace(b"{{version}}", version.encode())
            server.assets[route] = page.replace(b"{{instance}}", server.instance.encode()), mime
        server.drive, server.camera, server.photo_dir = drive, camera, args.photo_dir
        print(f"Fun-Robotics {version} listening on http://{args.host}:{args.port}", flush=True)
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

    if server and server.restart:
        os.execl("/bin/sh", "sh", str(WEB_DIR.parent / "start.sh"), *sys.argv[1:])


if __name__ == "__main__":
    main()
