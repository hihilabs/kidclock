"""After an update: does the clock restart the parts that still run the old code, and only those?"""
import json, os, shutil, stat, subprocess, sys, tempfile, time, unittest, urllib.request
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def code():
    try:
        return json.load(urllib.request.urlopen("http://127.0.0.1:8791/code", timeout=2)).get("code")
    except Exception:
        return None


@unittest.skipUnless(shutil.which("pkill"), "needs pkill")
class Refresh(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        for d in ("app", "pi", "examples"):
            shutil.copytree(os.path.join(ROOT, d), os.path.join(self.dir, d), ignore=shutil.ignore_patterns("__pycache__"))
        self.run_dir = os.path.join(self.dir, "run"); os.mkdir(self.run_dir)
        with open(os.path.join(self.dir, "run", "bluetoothctl"), "w") as f:  # the helper asks Bluetooth things at start
            f.write("#!/bin/sh\n")
        os.chmod(os.path.join(self.dir, "run", "bluetoothctl"), 0o755)
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            p.kill(); p.wait()
        shutil.rmtree(self.dir)

    def helper(self):
        p = subprocess.Popen(["python3", os.path.join(self.dir, "pi", "btagent.py")], env={**os.environ, "HOME": self.dir, "PATH": self.run_dir + ":" + os.environ["PATH"]}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        for _ in range(40):
            if code():
                return p
            time.sleep(0.1)
        self.fail("the helper didn't start")

    def refresh(self):
        out = subprocess.run([sys.executable, "-c", "import standalone; print(standalone.refresh_helpers())"], cwd=os.path.join(self.dir, "app"),
                             env={**os.environ, "KIDCLOCK_STANDALONE": "1", "XDG_RUNTIME_DIR": self.run_dir, "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip().splitlines()[-1]

    def test_current_helper_is_left_alone(self):
        p = self.helper()
        self.assertEqual(self.refresh(), "[]")
        self.assertIsNone(p.poll())

    def test_old_helper_is_restarted(self):
        p = self.helper()
        with open(os.path.join(self.dir, "pi", "btagent.py"), "a") as f:
            f.write("# a newer version\n")
        self.assertIn("Bluetooth helper", self.refresh())
        p.wait(5)

    def test_helper_from_before_this_existed(self):
        path = os.path.join(self.dir, "pi", "btagent.py")
        new = open(path).read()
        with open(path, "w") as f:
            f.write("import http.server as h\nclass H(h.BaseHTTPRequestHandler):\n    def do_GET(s):\n        s.send_response(404); s.end_headers()\n    def log_message(s, *a): pass\nh.HTTPServer(('127.0.0.1', 8791), H).serve_forever()\n")
        p = subprocess.Popen(["python3", path]); self.procs.append(p); time.sleep(0.8)
        with open(path, "w") as f:
            f.write(new)
        self.assertIn("Bluetooth helper", self.refresh())
        p.wait(5)

    def test_kiosk(self):
        cage = os.path.join(self.dir, "cage")
        shutil.copy(shutil.which("sleep"), cage)
        import hashlib
        now = hashlib.sha256(open(os.path.join(self.dir, "pi", "kiosk.sh"), "rb").read()).hexdigest()[:12]
        mark = os.path.join(self.run_dir, "kidclock-kiosk")
        self.assertEqual(self.refresh(), "[]")  # an older kiosk that left no mark isn't touched
        for text, want in ((now, "[]"), ("0" * 12, "['screen']")):
            with open(mark, "w") as f:
                f.write(text + "\n")
            self.assertEqual(self.refresh(), want)


class Private(unittest.TestCase):
    def test_files_with_keys_are_private(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "secrets.json.tmp"), "w").close()
            os.chmod(os.path.join(d, "secrets.json.tmp"), 0o644)
            code = "import server; server.save('secrets.json', {'a': 1}); server.save('chores.json', {})"
            subprocess.run([sys.executable, "-c", code], cwd=os.path.join(ROOT, "app"), env={**os.environ, "KIDCLOCK_DATA": d, "PYTHONDONTWRITEBYTECODE": "1"}, check=True)
            mode = lambda n: stat.S_IMODE(os.stat(os.path.join(d, n)).st_mode)
            self.assertEqual((mode("secrets.json"), mode("chores.json")), (0o600, 0o644))


if __name__ == "__main__":
    unittest.main()
