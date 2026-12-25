"""The motor sketch itself, compiled for the Arduino Mega and run in a simulator (simavr).

Needs arduino-cli with the arduino:avr core, gcc and libsimavr-dev; skipped when they are missing.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKETCH = os.path.join(os.path.dirname(HERE), "rov_mega")
READY = shutil.which("arduino-cli") and shutil.which("gcc") and os.path.exists("/usr/include/simavr/sim_avr.h")
if os.environ.get("ROV_NEED_SIM") and not READY:
    raise RuntimeError("arduino-cli, gcc or libsimavr-dev is missing")

ALL = ("2", "3", "5", "6", "7", "8", "11", "12")
DRIVE = "F 22 1 2:128 3:0 5:0 6:200 7:0 8:0 11:64 12:0"


@unittest.skipUnless(READY, "needs arduino-cli, gcc and libsimavr-dev")
class MegaSketch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.dir.cleanup)
        subprocess.run(["arduino-cli", "compile", "--fqbn", "arduino:avr:mega", "--output-dir", cls.dir.name, SKETCH],
                       check=True, stdout=subprocess.DEVNULL)
        cls.sim = os.path.join(cls.dir.name, "sim")
        subprocess.run(["gcc", "-Wall", "-O2", "-o", cls.sim, os.path.join(HERE, "mega_sim.c"), "-lsimavr", "-lelf"],
                       check=True)

    def setUp(self):
        self.p = subprocess.Popen([self.sim, os.path.join(self.dir.name, "rov_mega.ino.elf")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(self.p.stdout.close)
        self.addCleanup(self.p.wait)
        self.addCleanup(self.p.stdin.close)
        self.do("run 50")

    def do(self, command):
        self.p.stdin.write(command + "\n")
        self.p.stdin.flush()

    def ask(self, what):
        self.do(what)
        return self.p.stdout.readline().strip()

    def state(self):
        return json.loads(self.ask("state"))

    def assertOff(self):
        s = self.state()
        self.assertEqual((s["en22"], s["en30"], s["led"]), (0, 0, 0), s)
        self.assertEqual({p: s[p] for p in ALL}, dict.fromkeys(ALL, 0))

    def test_starts_switched_off(self):
        self.assertIn("ROV-MEGA READY", self.ask("out"))
        self.assertOff()

    def test_a_frame_drives_the_motors(self):
        self.do("send " + DRIVE)
        s = self.state()
        self.assertEqual((s["en22"], s["led"]), (1, 1))
        self.assertEqual([s[p] for p in ALL], [128, 0, 0, 200, 0, 0, 64, 0])

    def test_everything_stops_when_the_laptop_goes_quiet(self):
        self.do("send " + DRIVE)
        self.do("run 250")
        self.assertEqual(self.state()["en22"], 1)
        self.do("run 100")
        self.assertOff()
        self.assertIn("TIMEOUT", self.ask("out"))

    def test_a_long_frame_arrives_whole(self):
        self.do("send F 22 1 " + " ".join(f"2:{d:03d}" for d in range(100, 116)) + " " * 30)
        self.assertEqual(self.state()["2"], 115)

    def test_steady_frames_keep_it_running(self):
        for _ in range(20):
            self.do("send " + DRIVE)
            self.do("run 100")
        self.assertEqual(self.state()["2"], 128)
        self.assertNotIn("TIMEOUT", self.ask("out"))

    def test_only_valid_frames_keep_it_running(self):
        self.do("send " + DRIVE)
        for _ in range(4):
            self.do("run 90")
            self.do("send F 22 1 2:999")
        self.assertOff()

    def test_disarming_switches_off_at_once(self):
        self.do("send " + DRIVE)
        self.do("send F 22 0 2:0 3:0 5:0 6:0 7:0 8:0 11:0 12:0")
        self.assertOff()

    def test_bad_frames_change_nothing(self):
        for bad in ("F", "F 22", "F 22 2 2:10", "F 13 1 2:10", "F 60 1 2:10", "F 22 1 4:10", "F 22 1 13:10",
                    "F 22 1 2:256", "F 22 1 2:-1", "F 22 1 2", "F 22 1 2:10 99:1", "T 22 1 5 2:10",
                    "F 22 1 " + "2:9 " * 17, "hello", "G 22 1 2:10"):
            with self.subTest(bad):
                self.do("send " + bad)
                self.assertOff()

    def test_the_end_of_an_overlong_line_is_not_a_command(self):
        # The buffer holds 159 characters. What follows them used to be read as a new line.
        self.do("send " + "x" * 160 + "F 22 1 2:255")
        self.assertOff()
        self.do("send " + DRIVE)            # and the next proper line works again
        self.assertEqual(self.state()["2"], 128)

    def test_changing_the_enable_pin_switches_the_old_one_off(self):
        self.do("send " + DRIVE)
        self.do("send F 30 1 2:50")
        s = self.state()
        self.assertEqual((s["en22"], s["en30"]), (0, 1))
        self.do("run 350")
        self.assertOff()

    def test_the_arm_sound_and_back_to_driving(self):
        self.do("send T 22 1 1000 2:51")
        s = self.state()
        self.assertEqual(s["tone_top"], 1999)            # 2 MHz / 1000 Hz
        self.assertEqual(s["2"], 1999 * 51 // 255)
        self.do("send " + DRIVE)
        s = self.state()
        self.assertEqual((s["tone_top"], s["2"], s["6"]), (0, 128, 200))

    def test_the_sound_stops_too_when_the_laptop_goes_quiet(self):
        self.do("send T 22 1 1000 2:51")
        self.do("run 350")
        self.assertOff()
        self.assertEqual(self.state()["tone_top"], 0)

    def test_answers_ping(self):
        self.ask("out")
        self.do("send PING")
        self.assertIn("PONG", self.ask("out"))


if __name__ == "__main__":
    unittest.main()
