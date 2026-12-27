# Fun-Robotics — Python 3 / Picamera2

The controller uses Picamera2 and a ThunderBorg on I2C bus 1 at `0x15`.
At startup it checks the board ID, stops both motors and verifies the
communications failsafe. Battery voltage is sampled while stopped.

## Install dependencies

On Raspberry Pi OS Bookworm or newer:

```bash
sudo apt update
sudo apt install -y python3 python3-picamera2 python3-opencv python3-numpy i2c-tools
```

If uv is not installed:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
```

Enable I2C via `sudo raspi-config` → Interface Options → I2C → Enable.
If necessary, add your user to the hardware-access groups and log out/in:

```bash
sudo usermod -aG i2c,video "$USER"
sudo reboot
```

After rebooting, check the camera and controller (default address 0x15):

```bash
rpicam-hello --list-cameras
i2cdetect -y 1
```

The original `python3-picamera` package is NOT needed.

## Set up uv

Unzip this archive on the Raspberry Pi and open the extracted directory.

```bash
uv venv --python /usr/bin/python3 --system-site-packages
uv pip install smbus2
```

The virtual environment uses the Raspberry Pi OS Python so that it can see
apt-installed Picamera2, libcamera and OpenCV. Do not use a separately
downloaded Python for this configuration.

Verify the imports:

```bash
.venv/bin/python -c "from picamera2 import Picamera2; import cv2, smbus2; print('Imports OK')"
```

Keep `thunderborg.py` and the entire `web/` folder beside `diddyborg_web.py`.
Restart the server after editing the web files.

## Start with camera-only mode

```bash
uv run --no-project python diddyborg_web.py --camera-only
```

Find the Pi's IP address with `hostname -I` and open
`http://<PI_IP>:8080/` on your computer.

## Run the actual robot

Raise the robot's wheels off the floor. Verify motor voltage, wiring and
the physical emergency-stop circuit. Run:

```bash
uv run --no-project python diddyborg_web.py
```

Other options:

- `--address 0x15`: set board address if different from default.
- `--bus 1`: select I2C bus if different from default.
- `--no-flip`: leave the camera image unrotated.
- `--port 8080`: choose the web server port.
- `--photo-dir /home/mad/photos`: choose a photo destination.

Open `/` for click controls, `/hold` for hold controls and arrow keys,
or `/touch` for touch controls.

The default cap is 50% board output. The speed slider scales this cap.
For the six 12 V motors, check the combined current per channel and the
fully charged pack voltage before raising the limit with `--max-power`.
The ThunderBorg is rated for 5 A per channel. PWM does not limit current.
Check each wheel's direction at low speed before driving.

The camera uses MJPEG at `/camera.mjpg` at 15-30 fps.
In dim light, longer exposures can cause motion blur. Adjust `EXPOSURE_EV`
in `diddyborg_web.py` (default +1.0, neutral 0.0) and restart to tune brightness.
`/cam.jpg` serves a single frame.

## Start at Raspberry Pi OS desktop login

Create `~/.config/autostart/diddyborg.desktop` under the mad account.
Enable desktop auto-login for unattended startup.

```ini
[Desktop Entry]
Type=Application
Name=Fun-Robotics
Exec=/bin/sh /home/mad/fun-robotics/start.sh
Terminal=false
```

The script runs `git pull --ff-only` before every launch, including manual
runs. Use a trusted upstream branch and configure Git access without prompts.
If all three attempts fail, the server stays off. Run
`sh ~/fun-robotics/start.sh --camera-only` in a terminal to see errors.

## Running version and restart

The controls show the app version and Git revision captured at startup.
A dirty suffix indicates local changes to tracked files. Without Git metadata
only the app version appears. Bump `VERSION` in `diddyborg_web.py` for releases.

**Update & restart** stops motion and closes the camera before running
`sh start.sh` with the original options. The browser reloads after startup.
Anyone who can access the controls can trigger this. If the pull fails,
fix Git access on the Pi and run `sh start.sh` again.

## Changes and safety

- Uses Picamera2 with the RGB888 format, giving OpenCV BGR pixel order.
- Photos are saved in `~/diddyborg-photos` by default.
- The host refreshes motor commands while the browser is active. Movement
  expires when command refreshes stop; camera and photo requests do not
  refresh the drive lease. The hardware communications failsafe is enabled.
- If the browser loses focus, it requests a stop.
- Port 8080 avoids requiring root privileges in typical setups.
- The service is unauthenticated. Use only a trusted private network and
  never expose this port to the internet.
- A software timeout is not a substitute for a physical emergency stop.
- The bundled driver is a limited independent implementation using
  published protocol information. The real camera, I2C board, motor
  polarity and failsafe behavior still require hardware verification.

## References

- [Raspberry Pi camera software](https://www.raspberrypi.com/documentation/accessories/camera-software.html)
- [ThunderBorg I2C protocol reference](https://python-thunderborg.readthedocs.io/en/latest/_modules/tborg/tborg.html)
- [uv installation](https://docs.astral.sh/uv/getting-started/installation/)
