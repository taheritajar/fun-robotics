# DiddyBorg — Python 3 / Picamera2

This version uses the modern Raspberry Pi camera stack and includes a small,
independent `PicoBorgRev.py` driver for the PicoBorg Reverse. It is not the
original vendor driver. It checks the controller identity and enables the
board's communications failsafe before allowing movement.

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

After rebooting, check the camera and controller (default address 0x44):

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

The included `PicoBorgRev.py` must be in the same directory as `diddyborg_web.py`.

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

If the physical EPO switch is safely cleared but the board's latch still
needs resetting, start with `--reset-epo`. Do not bypass the EPO switch.

Other options:

- `--address 0x44`: set board address if different from default.
- `--bus 1`: select I2C bus if different from default.
- `--no-flip`: leave the camera image unrotated.
- `--port 8080`: choose the web server port.
- `--photo-dir /home/mad/photos`: choose a photo destination.

Open `/` for click controls, `/hold` for hold controls and arrow keys,
or `/touch` for touch controls.

The original nominal motor/battery voltages (6 V and 12 V) are retained,
so commands are capped at 50% board output. Verify these ratings for your
hardware, and verify each wheel's direction at low speed before driving.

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
  polarity, EPO and failsafe behavior still require hardware verification.

## References

- [Raspberry Pi camera software](https://www.raspberrypi.com/documentation/accessories/camera-software.html)
- [PicoBorg Reverse I2C protocol reference (independent Rust library)](https://docs.rs/picoborgrev/latest/src/picoborgrev/lib.rs.html)
- [uv installation](https://docs.astral.sh/uv/getting-started/installation/)
