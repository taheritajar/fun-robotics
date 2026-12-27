"""ThunderBorg I2C commands. The drive thread serializes board access."""
import math

BOARD_ID = 0x15
GET_ID = 0x99
MOTOR_A = (8, 9)  # forward, reverse
MOTOR_B = (11, 12)
ALL_OFF = 14
SET_FAILSAFE = 19
GET_FAILSAFE = 20
GET_VOLTAGE = 21


class ThunderBorg:
    def __init__(self, bus=1, address=0x15):
        from smbus2 import SMBus, i2c_msg

        if not 0x03 <= address <= 0x77:
            raise ValueError("Expected a 7-bit I2C address")
        self.address = address
        self.message = i2c_msg
        self.bus = SMBus(bus)
        try:
            identity = self._read(GET_ID)[1]
            if identity != BOARD_ID:
                raise OSError(f"Unexpected device ID 0x{identity:02x} at 0x{address:02x}")
            self.stop()
            self._write(SET_FAILSAFE, 1)
            if self._read(GET_FAILSAFE)[1] != 1:
                raise OSError("ThunderBorg communications failsafe did not enable")
        except BaseException:
            self.bus.close()
            raise

    def _write(self, *data):
        self.bus.i2c_rdwr(self.message.write(self.address, list(data)))

    def _read(self, command):
        # ThunderBorg expects separate write and read transactions.
        for _ in range(3):
            self._write(command)
            reply = self.message.read(self.address, 6)
            self.bus.i2c_rdwr(reply)
            data = list(reply)
            if len(data) == 6 and data[0] == command:
                return data
        raise OSError(f"Invalid ThunderBorg reply to command 0x{command:02x}")

    def voltage(self):
        data = self._read(GET_VOLTAGE)
        raw = (data[1] << 8) | data[2]
        if raw > 1023:
            raise OSError("Invalid battery reading")
        return raw * 36.3 / 1023

    def set_motors(self, motor_a, motor_b):
        if not all(map(math.isfinite, (motor_a, motor_b))):
            raise ValueError("Motor power must be finite")
        for (forward, reverse), power in ((MOTOR_A, motor_a), (MOTOR_B, motor_b)):
            pwm = int(min(abs(power), 1.0) * 255)
            self._write(reverse if power < 0 else forward, pwm)

    def stop(self):
        self._write(ALL_OFF, 0)

    def close(self):
        try:
            self.stop()
        finally:
            self.bus.close()
