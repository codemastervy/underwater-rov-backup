"""Tests for photos and videos, the driving time, going back to an older version, and the safety checks around them."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from test_dashboard import ROOT, DashboardTest, camera, dashboard, pygame, rov
from dashboard import health
import updater


class SafetyTests(DashboardTest):
    def test_the_sound_test_stops_with_the_panel_switch(self):
        on = mock.patch.object(self.rov, "switch_on", return_value=True)
        with on as switch:
            self.rov.test_sound()
            self.rov.tick()
            self.assertTrue(self.rov.tune)
            switch.return_value = False
            self.rov.tick()
        self.assertFalse(self.rov.tune)
        self.assertEqual(self.rov.gpio.state[self.rov.enable_pin], 0)

    def test_the_motor_test_needs_the_panel_switch(self):
        with mock.patch.object(self.rov, "switch_on", return_value=False), mock.patch("builtins.input"), \
                mock.patch("builtins.print"), mock.patch.object(self.rov.thrusters[0], "apply") as spin, \
                mock.patch.object(rov.sys, "stdin", mock.Mock(readline=lambda: "")), \
                mock.patch.object(rov.select, "select", return_value=([1], [], [])):
            rov.motor_test(self.rov)
        spin.assert_not_called()
        self.assertEqual(self.rov.gpio.state[self.rov.enable_pin], 0)

    def test_files_in_a_folder_of_somebody_else_are_not_used(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, ROV_RUN_DIR=folder):
            self.assertEqual(rov.run_dir(), folder)
            with mock.patch.object(rov.os, "getuid", return_value=os.getuid() + 1), self.assertRaises(SystemExit):
                rov.run_dir()
            link = os.path.join(folder, "link")
            os.symlink(ROOT, link)
            with mock.patch.dict(os.environ, ROV_RUN_DIR=link), self.assertRaises(SystemExit):
                rov.run_dir()


class DrivingTimeTests(DashboardTest):
    def setUp(self):
        super().setUp()
        link = mock.patch.object(self.rov, "control_link", return_value=True)
        link.start()
        self.addCleanup(link.stop)

    def drive(self, seconds):
        self.rov.armed, self.rov.armed_since = True, time.monotonic() - seconds

    def test_time_adds_up(self):
        self.drive(65)
        self.step()
        self.assertEqual(int(self.app.status.armed_secs), 65)
        self.rov.disarm("test")
        self.drive(10)
        self.step()
        self.assertEqual(int(self.app.status.driven_secs), 75)
        self.assertEqual(int(self.app.status.armed_secs), 10)

    def test_the_reminder_comes_once_per_stretch(self):
        self.rov.reminder = 600
        with mock.patch.object(self.rov, "say") as say:
            for seconds, times in ((599, 0), (601, 1), (700, 1), (1201, 2)):
                self.drive(seconds)
                self.rov.remind()
                self.rov.remind()
                self.assertEqual(say.call_count, times, seconds)
        self.assertIn("20 min", say.call_args[0][0])

    def test_it_is_off_by_default(self):
        self.drive(90000)
        with mock.patch.object(self.rov, "say") as say:
            self.rov.remind()
        say.assert_not_called()


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class MediaTests(DashboardTest):
    def setUp(self):
        super().setUp()
        self.media = os.path.join(self.dir, "ROV")
        clip = os.path.join(self.dir, "clip.avi")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=640x480:r=30:d=2",
                        "-c:v", "mjpeg", clip], check=True)
        for patch in (mock.patch.object(camera, "media_folder", lambda: self.media),
                      mock.patch.object(camera.Camera, "source",
                                        lambda _: ["-re", "-stream_loop", "-1", "-i", clip])):
            patch.start()
            self.addCleanup(patch.stop)
        self.press(pygame.K_F2)
        self.until(lambda: self.app.camera.fresh)

    def until(self, done, seconds=8):
        end = time.monotonic() + seconds
        while not done():
            self.assertLess(time.monotonic(), end, self.app.camera.error)
            self.step(1)

    def test_a_photo(self):
        self.click("PHOTO")
        self.until(lambda: any(name.endswith(".png") for name in os.listdir(self.media)))
        time.sleep(0.3)
        with open(os.path.join(self.media, os.listdir(self.media)[0]), "rb") as f:
            self.assertEqual(pygame.image.load(f, "x.png").get_size(), (640, 480))

    def test_a_video_goes_on_while_another_page_is_open(self):
        self.click("record")
        self.assertTrue(self.app.camera.recording)
        self.until(lambda: self.app.camera.fresh)
        self.press(pygame.K_F1)
        end = time.monotonic() + 1.5
        self.until(lambda: time.monotonic() > end)
        self.assertTrue(self.app.camera.running)
        self.press(pygame.K_F2)
        self.click("record")
        self.assertFalse(self.app.camera.recording)
        video, = os.listdir(self.media)
        frames = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-show_entries", "stream=nb_read_packets",
                                 "-of", "csv=p=0", os.path.join(self.media, video)], capture_output=True, text=True)
        self.assertGreater(int(frames.stdout.strip().strip(",")), 20)
        self.until(lambda: self.app.camera.fresh)          # and the live picture comes back

    def test_a_full_card_ends_the_recording(self):
        self.click("record")
        with mock.patch.object(camera, "room", return_value=False):
            self.app.camera._room_at = 0
            self.step(1)
            self.assertFalse(self.app.camera.recording)
            self.assertIn("no room", self.app.camera.problem)
            self.assertFalse(self.app.camera.record(True))

    def test_recording_never_interrupts_the_camera_autopilot(self):
        with mock.patch.object(type(self.app.status), "ap_mode", "line", create=True):
            self.app.status.ap_mode = "line"
            page = self.app.pages["camera"]
            with mock.patch.object(self.app.link, "poll"):
                where = dict(self.app.ui.widgets)["record"].center
                pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=where, button=1))
                self.app.frame()
                self.app.frame()
        self.assertIs(self.app.page, page)
        self.assertFalse(self.app.camera.recording)

    def test_two_files_in_one_second(self):
        first = camera.new_file(".mkv")
        open(first, "w").close()
        self.assertNotEqual(first, camera.new_file(".mkv"))


class HealthTests(unittest.TestCase):
    def check(self, **files):
        with tempfile.TemporaryDirectory() as folder:
            os.mkdir(os.path.join(folder, "BAT0"))
            for name, text in files.items():
                with open(os.path.join(folder, name.replace("_", "/")), "w") as f:
                    f.write(text + "\n")
            with mock.patch.multiple(health, ZONE=folder + "/zone", THROTTLED=folder + "/power",
                                     BATTERIES=folder + "/BAT*"):
                return health.check()

    def test_a_healthy_pi(self):
        self.assertEqual(self.check(zone="51234", power="0"), ("51 °C · power OK", ""))

    def test_problems(self):
        self.assertIn("too weak", self.check(zone="51234", power="50005")[1])
        self.assertEqual(self.check(zone="51234", power="50000"), ("51 °C · power was too low", ""))
        self.assertIn("82 °C", self.check(zone="82000", power="0")[1])
        self.assertIn("15%", self.check(BAT0_capacity="15", BAT0_status="Discharging")[1])
        self.assertEqual(self.check(BAT0_capacity="15", BAT0_status="Charging")[1], "")

    def test_nothing_known(self):
        self.assertEqual(self.check(), ("", ""))
        self.assertEqual(self.check(zone="?", power="?")[1], "")


class GoBackTests(DashboardTest):
    def setUp(self):
        super().setUp()
        self.here = os.path.join(self.dir, "app")
        self.new = os.path.join(self.dir, "new")
        for folder, version in ((self.here, "a" * 40), (self.new, "b" * 40)):
            os.makedirs(os.path.join(folder, "dashboard"))
            for name in ("rov.py", "dashboard/app.py", "VERSION"):
                with open(os.path.join(folder, name), "w") as f:
                    f.write(version if name == "VERSION" else f"version = '{version}'\n")
        with open(os.path.join(self.here, "config.toml"), "w") as f:
            f.write("mine")
        for patch in (mock.patch.multiple(updater, HERE=self.here, PREVIOUS=os.path.join(self.here, "previous"),
                                          VERSION_FILE=os.path.join(self.here, "VERSION")),
                      mock.patch.object(updater, "download", lambda sha, into: self.new),
                      mock.patch.object(updater, "install_files", self.install)):
            patch.start()
            self.addCleanup(patch.stop)
        self.updater = updater.Updater()
        self.updater.latest = "b" * 40

    @staticmethod
    def install(src, dest):
        updater.copy_files(src, dest)
        return []

    def read(self, name):
        with open(os.path.join(self.here, name)) as f:
            return f.read().strip()

    def test_there_and_back(self):
        self.assertFalse(self.updater.can_go_back)
        self.updater._install()
        self.assertEqual((self.updater.state, self.read("VERSION")), ("done", "b" * 40))
        again = updater.Updater()                       # the app has opened again
        self.assertTrue(again.can_go_back)
        again.go_back()
        self.assertEqual((again.state, self.read("VERSION")), ("done", "a" * 40))
        self.assertIn("a" * 40, self.read("rov.py"))
        self.assertIn("a" * 40, self.read("dashboard/app.py"))
        self.assertEqual(self.read("config.toml"), "mine")
        self.assertFalse(updater.Updater().can_go_back)

    def test_a_version_that_cannot_start_is_refused(self):
        with open(os.path.join(self.new, "dashboard", "app.py"), "w") as f:
            f.write("def broken(:\n")
        self.updater._install()
        self.assertEqual(self.updater.state, "failed")
        self.assertIn("app.py", self.updater.text)
        self.assertEqual(self.read("VERSION"), "a" * 40)
        self.assertFalse(os.path.exists(os.path.join(self.here, "previous")))

    def test_the_button_asks_first_and_not_while_armed(self):
        self.updater._install()
        self.app.updater = updater.Updater()
        self.app.updater.state, self.app.updater.next_check = "current", float("inf")
        self.press(pygame.K_F6)
        self.click("go back")
        self.assertTrue(self.app.dialogs)
        with mock.patch.object(self.rov, "control_link", return_value=True):
            self.rov.armed = True
            self.step()
        self.app.pages["system"]._go_back()
        self.assertEqual(self.read("VERSION"), "b" * 40)


if __name__ == "__main__":
    unittest.main()
