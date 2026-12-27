"""Hardware-free regression tests. Run with python -m unittest."""
import io
import threading
import unittest
from unittest.mock import Mock, patch

from diddyborg_web import Drive, WebServer, motor_outputs
from thunderborg import ThunderBorg


class WebServerTests(unittest.TestCase):
    def test_stream_sends_successive_frames(self):
        handler = Mock()
        handler.wfile = io.BytesIO()
        camera = handler.server.camera
        camera.next_frame.side_effect = [b"one", b"two", None]
        WebServer.stream_camera(handler)
        part = b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 3\r\n\r\n"
        self.assertEqual(handler.wfile.getvalue(), part + b"one\r\n" + part + b"two\r\n")
        camera.next_frame.assert_called_with(b"two")


    @patch("http.server.BaseHTTPRequestHandler.log_message")
    def test_logging_before_request_parsing(self, log):
        handler = WebServer.__new__(WebServer)
        handler.log_message("Request timed out")
        log.assert_called_once_with("Request timed out")

        handler.path = "/cam.jpg?123"
        handler.log_message("Camera frame")
        self.assertEqual(log.call_count, 1)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        module = Mock()
        self.bus = module.SMBus.return_value
        self.writes = []
        self.replies = {153: 21, 20: 1, 21: 2}

        def write(address, data):
            self.assertEqual(address, 0x15)
            self.writes.append(data)
            return data

        def read(address, length):
            self.assertEqual(length, 6)
            command = self.writes[-1][0]
            return [command, self.replies[command], 0, 0, 0, 0]

        module.i2c_msg.write.side_effect = write
        module.i2c_msg.read.side_effect = read
        self.messages = module.i2c_msg
        modules = patch.dict("sys.modules", smbus2=module)
        modules.start()
        self.addCleanup(modules.stop)

    def test_commands(self):
        board = ThunderBorg()
        self.assertEqual(self.writes, [[153], [14, 0], [19, 1], [20]])
        self.assertAlmostEqual(board.voltage(), 512 * 36.3 / 1023)
        board.set_motors(0.5, -1)
        board.set_motors(-1, 0.5)
        board.close()
        self.assertEqual(self.writes[-5:], [[8, 127], [12, 255], [9, 255],
                                           [11, 127], [14, 0]])
        self.bus.close.assert_called_once()

    def test_wrong_board(self):
        self.replies[153] = 0
        with self.assertRaises(OSError):
            ThunderBorg()
        self.assertEqual(self.writes, [[153]])

    def test_wrong_echo(self):
        self.messages.read.side_effect = lambda *_: [0, 21, 0, 0, 0, 0]
        with self.assertRaises(OSError):
            ThunderBorg()
        self.assertEqual(self.writes, [[153]] * 3)

    def test_failsafe_required(self):
        self.replies[20] = 0
        with self.assertRaises(OSError):
            ThunderBorg()
        self.bus.close.assert_called_once()

    def test_custom_power(self):
        self.assertEqual(motor_outputs(1, -0.5, 0.8), (0.8, -0.4))

    def test_arrow_directions(self):
        # Forward, reverse, spin left, spin right in ThunderBorg channel order.
        self.assertEqual(motor_outputs(1, 1), (0.5, 0.5))
        self.assertEqual(motor_outputs(-1, -1), (-0.5, -0.5))
        self.assertEqual(motor_outputs(-1, 1), (-0.5, 0.5))
        self.assertEqual(motor_outputs(1, -1), (0.5, -0.5))

    def test_drive_expires(self):
        board = Mock()
        stopped = threading.Event()
        board.stop.side_effect = stopped.set
        drive = Drive(board)
        self.addCleanup(drive.close)
        drive.set(1, 0.5)
        self.assertTrue(stopped.wait(2))
        board.set_motors.assert_called_with(0.5, 0.25)

    def test_camera_only(self):
        drive = Drive(None)
        self.addCleanup(drive.close)
        with self.assertRaises(RuntimeError):
            drive.set(1, 1)
