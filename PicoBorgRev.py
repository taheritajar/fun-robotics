"""Minimal, independently implemented PicoBorg Reverse I2C driver.

Only the commands used by the DiddyBorg controller are implemented.
Protocol reference: https://docs.rs/picoborgrev/latest/src/picoborgrev/lib.rs.html
Not the official PiBorg driver; verify on real hardware with wheels raised.
"""
from math import isfinite
from threading import RLock
from smbus2 import SMBus, i2c_msg


class PicoBorgRev:
    def __init__(self, bus=1, address=0x44):
        if not 0x03 <= address <= 0x77:
            raise ValueError("Expected a 7-bit I2C address")
        self.i2cAddress = address
        self._lock = RLock()
        self._bus = SMBus(bus)
        self.foundChip = False
        try:
            board_id = self._read(0x99)
            if board_id != 0x15:
                raise OSError(f"Unexpected device ID 0x{board_id:02x} at 0x{address:02x}")
            self.foundChip = True
            self.MotorsOff()
            self.SetCommsFailsafe(True)
            if self._read(18) != 1:
                raise OSError("PicoBorg communications failsafe did not enable")
        except BaseException:
            if self.foundChip:
                try:
                    self.MotorsOff()
                except OSError:
                    pass
            self._bus.close()
            raise

    def _read(self, command):
        with self._lock:
            request = i2c_msg.write(self.i2cAddress, [command])
            reply = i2c_msg.read(self.i2cAddress, 2)
            self._bus.i2c_rdwr(request, reply)
            return list(reply)[1]

    def _write(self, command, value=0):
        with self._lock:
            self._bus.i2c_rdwr(i2c_msg.write(self.i2cAddress, [command, value]))

    @staticmethod
    def _pwm(power):
        power = float(power)
        if not isfinite(power):
            raise ValueError("Motor power must be finite")
        return int(min(1.0, abs(power)) * 255)

    def SetMotor1(self, power):
        self._write(4 if power < 0 else 3, self._pwm(power))

    def SetMotor2(self, power):
        self._write(7 if power < 0 else 6, self._pwm(power))

    def MotorsOff(self):
        self._write(9)

    def SetCommsFailsafe(self, enabled):
        self._write(17, int(bool(enabled)))

    def GetEpo(self):
        return bool(self._read(11))

    def ResetEpo(self):
        self._write(10)

    def SetLed(self, enabled):
        self._write(1, int(bool(enabled)))

    def close(self):
        try:
            self.MotorsOff()
        finally:
            self._bus.close()
