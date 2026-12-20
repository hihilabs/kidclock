"""Made-up Pis: each test builds a small fake /sys and asks kidclock_hw.py what it sees."""
import json, os, subprocess, sys, tempfile, unittest, weakref
HW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pi", "kidclock_hw.py")
TOUCH = 'I: Bus=0018\nN: Name="%s"\nB: ABS=265800000000003\n\n'
KEYS = 'I: Bus=0003\nN: Name="USB Keyboard"\nB: ABS=100000000\n\n'


class Pi:
    def __init__(self, model, files):
        self.dir = tempfile.TemporaryDirectory()
        self._clean = weakref.finalize(self, self.dir.cleanup)
        self.put("/proc/device-tree/model", model + "\0")
        self.put("/proc/meminfo", "MemTotal:        3887000 kB\n")
        for k, v in files.items():
            self.put(k, v)

    def put(self, path, text):
        p = self.dir.name + path
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)

    def screen(self, name, mode):
        self.put(f"/sys/class/drm/card1-{name}/status", "connected\n")
        self.put(f"/sys/class/drm/card1-{name}/modes", mode + "\n")
        return self

    def radio(self, name, usb, blocked=False, n=0):
        real = f"/sys/devices/{'usb1/1-1' if usb else 'serial0'}/bluetooth/{name}"
        self.put(real + "/uevent", "")
        os.makedirs(self.dir.name + "/sys/class/bluetooth", exist_ok=True)
        os.symlink(self.dir.name + real, self.dir.name + "/sys/class/bluetooth/" + name)
        for f, v in (("name", name), ("type", "bluetooth"), ("soft", "1" if blocked else "0"), ("hard", "0")):
            self.put(f"/sys/class/rfkill/rfkill{n}/{f}", v + "\n")
        return self

    def ask(self, *args):
        out = subprocess.run([sys.executable, HW, *args], capture_output=True, text=True, env={**os.environ, "KIDCLOCK_HW_ROOT": self.dir.name})
        assert out.returncode == 0, out.stderr
        return out.stdout.strip()

    def see(self):
        return json.loads(self.ask("--json"))


JACK = " 0 [Headphones     ]: bcm2835_headpho - bcm2835 Headphones\n                      bcm2835 Headphones\n"
HDMI = " 1 [vc4hdmi0       ]: vc4-hdmi - vc4-hdmi-0\n                      vc4-hdmi-0\n"


class Hardware(unittest.TestCase):
    def test_big_touchscreen_is_turned(self):
        pi = Pi("Raspberry Pi 4 Model B Rev 1.2", {"/proc/bus/input/devices": KEYS + TOUCH % "Goodix", "/proc/asound/cards": JACK + HDMI}).screen("DSI-1", "720x1280").radio("hci0", False)
        self.assertEqual(pi.ask("--screen"), "DSI-1 90")
        d = pi.see()
        self.assertEqual((d["model"], d["touch"], d["sound"], d["notes"]), ("Raspberry Pi 4 Model B Rev 1.2", ["Goodix"], ["the headphone jack"], []))

    def test_old_small_touchscreen_is_not_turned(self):
        pi = Pi("Raspberry Pi 3 Model B Plus Rev 1.3", {"/proc/bus/input/devices": TOUCH % "FT5406", "/proc/asound/cards": JACK}).screen("DSI-1", "800x480").radio("hci0", False).radio("hci1", True, n=1)
        self.assertEqual(pi.ask("--screen"), "DSI-1 normal")
        d = pi.see()
        self.assertEqual([b["kind"] for b in d["bluetooth"]], ["built in", "USB dongle"])
        self.assertIn("Two Bluetooth radios", d["notes"][0])

    def test_pi5_has_no_headphone_jack(self):
        d = Pi("Raspberry Pi 5 Model B Rev 1.0", {"/proc/bus/input/devices": TOUCH % "Goodix", "/proc/asound/cards": HDMI}).screen("DSI-2", "720x1280").radio("hci0", False).see()
        self.assertEqual(d["sound"], [])
        self.assertIn("no headphone jack", " ".join(d["notes"]))

    def test_monitor_counts_as_sound(self):
        pi = Pi("Raspberry Pi 4 Model B Rev 1.5", {"/proc/asound/cards": JACK + HDMI}).screen("HDMI-A-1", "1920x1080")
        self.assertEqual(pi.ask("--screen"), "HDMI-A-1 normal")
        self.assertEqual(pi.see()["sound"], ["the headphone jack", "the monitor"])

    def test_problems_are_said_out_loud(self):
        pi = Pi("Raspberry Pi 4 Model B Rev 1.2", {"/cmd/vcgencmd_get_throttled": "throttled=0x50005", "/proc/bus/input/devices": KEYS}).screen("DSI-1", "720x1280").radio("hci0", False, blocked=True)
        notes = " ".join(pi.see()["notes"])
        for words in ("touch isn't", "switched off", "power supply", "hot"):
            self.assertIn(words, notes)

    def test_nothing_plugged_in(self):
        pi = Pi("Raspberry Pi 4 Model B Rev 1.2", {})
        self.assertEqual(pi.ask("--screen"), "")
        self.assertIn("No screen found", pi.see()["notes"][0])


if __name__ == "__main__":
    unittest.main()
