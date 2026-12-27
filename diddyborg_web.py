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


class Drive:
    def __init__(self, board):
        self.board = board
        self.lock = threading.Lock()
        self.closed = threading.Event()
        self.speed = (0.0, 0.0)
        self.deadline = 0.0
        self.error = None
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
                self.board.MotorsOff()

    def loop(self):
        moving = False
        while not self.closed.wait(0.05):
            with self.lock:
                if not self.board or self.error:
                    continue
                try:
                    if time.monotonic() < self.deadline and any(self.speed):
                        left, right = self.speed
                        # Preserve the motor mapping and polarity in the original script.
                        self.board.SetMotor1(right * MAX_POWER)
                        self.board.SetMotor2(-left * MAX_POWER)
                        moving = True
                    elif moving:
                        self.board.MotorsOff()
                        self.speed = (0.0, 0.0)
                        moving = False
                except Exception as exc:
                    self.error = f"Motor communication error: {exc}"
                    self.speed = (0.0, 0.0)
                    self.deadline = 0.0
                    print(self.error, flush=True)
                    try:
                        self.board.MotorsOff()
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


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DiddyBorg</title><style>
body{font:16px system-ui,sans-serif;max-width:680px;margin:20px auto;padding:0 12px;background:#fafafa;color:#20232b}
h1{font-size:24px}nav{display:flex;gap:16px;margin-bottom:12px}a{color:#135eac}
img{width:100%;max-height:420px;object-fit:contain;background:#161616;border-radius:8px}
.controls{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:12px 0}
button{padding:20px 6px;min-height:60px;font-size:16px;font-weight:600;touch-action:none}
.stop{grid-column:1/-1;background:#b52026;color:white;border:0;border-radius:5px}
input{width:100%}#status{min-height:1.5em}button:focus-visible{outline:3px solid #135eac}
</style></head><body>
<h1>DiddyBorg</h1><nav><a href="/">Click</a><a href="/hold">Hold / keyboard</a><a href="/touch">Touch</a></nav>
<img id="camera" src="/cam.jpg" alt="Robot camera view">
<div id="status" aria-live="polite">Stopped</div>
<div class="controls">
<button data-drive="-1,1">Spin left</button>
<button data-drive="1,1">Forward</button>
<button data-drive="1,-1">Spin right</button>
<button data-drive="0,1">Turn left</button>
<button data-drive="-1,-1">Reverse</button>
<button data-drive="1,0">Turn right</button>
<button class="stop" id="stop">Stop</button>
</div>
<label for="speed">Speed: <span id="speedlabel">100%</span></label>
<input id="speed" type="range" min="0" max="100" value="100">
<button id="photo">Save photo</button>
<script>
const hold = location.pathname !== "/";
let desired=[0,0], inflight=false, keys=new Set();
const speed=document.getElementById("speed"),status=document.getElementById("status");
speed.oninput=()=>document.getElementById("speedlabel").textContent=speed.value+"%";
function drive(l,r){desired=[l,r];send()}
function stop(){keys.clear();drive(0,0)}
async function send(){
  if(inflight)return;
  inflight=true;
  const current=[...desired], k=Number(speed.value)/100;
  try{
    const moving=current.some(Boolean)&&k>0;
    const target=moving?"/set/"+(current[0]*k)+"/"+(current[1]*k):"/off";
    const response=await fetch(target,{cache:"no-store",signal:AbortSignal.timeout(500)});
    const message=await response.text();
    if(!response.ok){desired=[0,0];keys.clear()}
    status.textContent=message;
  }catch(e){desired=[0,0];keys.clear();status.textContent="Connection lost; motor command expires"}
  finally{inflight=false}
}
setInterval(()=>{if(desired.some(Boolean))send();else if(status.textContent.startsWith("Speeds:"))send()},150);
document.querySelectorAll("[data-drive]").forEach(button=>{
  const values=button.dataset.drive.split(",").map(Number);
  if(hold){
    button.onpointerdown=e=>{e.preventDefault();button.setPointerCapture(e.pointerId);drive(...values)};
    button.onpointerup=stop;button.onpointercancel=stop;button.onlostpointercapture=stop;
  }else{button.onclick=()=>drive(...values)}
});
document.getElementById("stop").onclick=stop;
function keyboard(){
  let l=0,r=0;
  const up=keys.has("ArrowUp"),down=keys.has("ArrowDown"),
        left=keys.has("ArrowLeft"),right=keys.has("ArrowRight");
  if(up&&!down){l=left&&!right?0.1:1;r=right&&!left?0.1:1}
  else if(down&&!up){l=left&&!right?-0.1:-1;r=right&&!left?-0.1:-1}
  else if(!up&&!down&&left!==right){l=left?-1:1;r=-l}
  drive(l,r);
}
if(hold){
  addEventListener("keydown",e=>{if(e.key.startsWith("Arrow")){e.preventDefault();keys.add(e.key);keyboard()}});
  addEventListener("keyup",e=>{if(e.key.startsWith("Arrow")){e.preventDefault();keys.delete(e.key);keyboard()}});
}
addEventListener("blur",stop);
document.addEventListener("visibilitychange",()=>{if(document.hidden)stop()});
addEventListener("pagehide",()=>{desired=[0,0];fetch("/off",{keepalive:true}).catch(()=>{})});
document.getElementById("photo").onclick=async()=>{
  try{const r=await fetch("/photo",{cache:"no-store"});status.textContent=await r.text()}catch(e){status.textContent="Photo request failed"}
};
const image=document.getElementById("camera");
function refresh(){setTimeout(()=>{image.src="/cam.jpg?"+Date.now()},500)}
image.onload=refresh;image.onerror=refresh;if(image.complete)refresh();
send();
</script></body></html>"""

STREAM = """<!doctype html><html><body style="margin:0;text-align:center"><img id="cam" src="/cam.jpg" alt="Robot camera" style="max-width:100%;width:640px"><script>
const cam=document.getElementById("cam");function refresh(){setTimeout(()=>cam.src="/cam.jpg?"+Date.now(),500)}cam.onload=refresh;cam.onerror=refresh;if(cam.complete)refresh();
</script></body></html>"""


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
        if path in ("/", "/hold", "/touch"):
            self.send(PAGE, "text/html; charset=utf-8")
        elif path == "/stream":
            self.send(STREAM, "text/html; charset=utf-8")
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
        if self.path.split("?")[0] not in ("/cam.jpg", "/off") and not self.path.startswith("/set/"):
            super().log_message(fmt, *args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--bus", type=int, default=1)
    parser.add_argument("--address", type=lambda val: int(val, 0), default=0x44)
    parser.add_argument("--photo-dir", type=Path, default=Path.home() / "diddyborg-photos")
    parser.add_argument("--no-flip", action="store_true", help="Do not rotate the camera image 180 degrees")
    parser.add_argument("--camera-only", action="store_true", help="Test the camera without motor hardware")
    parser.add_argument("--reset-epo", action="store_true", help="Reset the EPO latch only after verifying the physical stop switch is clear")
    args = parser.parse_args()
    args.photo_dir.mkdir(parents=True, exist_ok=True)
    drive = camera = server = None
    board = None
    try:
        if not args.camera_only:
            from PicoBorgRev import PicoBorgRev
            board = PicoBorgRev(args.bus, args.address)
            if args.reset_epo:
                board.ResetEpo()
            if board.GetEpo():
                raise RuntimeError("Emergency stop latched. Check the physical switch and restart with --reset-epo only when safe.")
            print(f"PicoBorg Reverse verified at 0x{args.address:02x}")
        drive = Drive(board)
        camera = Camera(flip=not args.no_flip)
        server = ThreadingHTTPServer((args.host, args.port), WebServer)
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
