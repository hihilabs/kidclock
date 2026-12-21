"""A small stand-in for Audiobookshelf 2.x, just the parts kidclock's Stories use.

Same shapes as the real server (checked against its 2.38 source): /status, /login, users and API
keys, tag-restricted libraries, /api/me progress, covers, playback sessions with direct-play
tracks, Range requests on the audio files, and session sync and close.
Run it alone for the browser tests: python3 fake_abs.py 13378
"""
import io
import json
import math
import re
import sys
import threading
import time
import uuid
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201a2c5a7f70000000049454e44ae426082")


def tone(secs, hz):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(1); w.setframerate(8000)
        w.writeframes(bytes(int(128 + 60 * math.sin(2 * math.pi * hz * i / 8000)) for i in range(int(secs * 8000))))
    return buf.getvalue()


class ABS:
    def __init__(self, track_secs=12):
        self.users = {"u-root": {"id": "u-root", "username": "admin", "type": "root", "password": "secret", "isActive": True,
                                 "permissions": {"accessAllTags": True}, "itemTagsSelected": [], "progress": {}}}
        self.tokens = {}
        self.files = {}
        self.items = {}
        self.sessions = {}
        self.log = []
        self.key_n = 0
        for item, title, author, tags, n in (("book-a", "Peter Pan", "J. M. Barrie", ["Kids"], 3),
                                              ("book-b", "The Velveteen Rabbit", "Margery Williams", ["Kids"], 1),
                                              ("grown-1", "A Grown-up Thriller", "Someone", [], 1)):
            tracks = []
            for i in range(n):
                ino = str(100 + len(self.files) + 1)
                self.files[ino] = tone(track_secs, 330 + 110 * i)
                tracks.append({"index": i + 1, "ino": ino, "duration": float(track_secs), "title": f"Chapter {i + 1}"})
            self.items[item] = {"id": item, "title": title, "author": author, "tags": tags, "tracks": tracks}

    def user_for(self, h):
        m = re.match(r"Bearer (.+)", h.headers.get("Authorization", ""))
        return self.users.get(self.tokens.get(m.group(1))) if m else None

    def can_see(self, user, item):
        if user["permissions"].get("accessAllTags", True):
            return True
        return bool(set(item["tags"]) & set(user.get("itemTagsSelected") or []))

    def duration(self, item):
        return sum(t["duration"] for t in item["tracks"])


class Handler(BaseHTTPRequestHandler):
    abs = None

    def log_message(self, *a):
        pass

    def send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def nope(self, code):
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        a, p = self.abs, self.path.split("?")[0]
        a.log.append(("GET", p, self.headers.get("Range")))
        if p == "/status":
            return self.send({"app": "audiobookshelf", "serverVersion": "2.38.0", "isInit": True})
        if p == "/_test/state":
            return self.send({"users": {u["username"]: {k: v for k, v in u.items() if k != "password"} for u in a.users.values()},
                              "sessions": list(a.sessions), "log": a.log[-60:]})
        user = a.user_for(self)
        if not user:
            return self.nope(401)
        if p == "/api/users":
            return self.send({"users": [{k: v for k, v in u.items() if k not in ("password", "progress")} for u in a.users.values()]}) \
                if user["type"] in ("root", "admin") else self.nope(403)
        if p == "/api/libraries":
            return self.send({"libraries": [{"id": "lib1", "name": "Audio Books", "mediaType": "book"}]})
        if p == "/api/libraries/lib1/items":
            res = [{"id": i["id"], "media": {"duration": a.duration(i), "metadata": {"title": i["title"], "authorName": i["author"], "narratorName": "A Reader"}}}
                   for i in a.items.values() if a.can_see(user, i)]
            return self.send({"results": res, "total": len(res)})
        if p == "/api/me":
            return self.send({"id": user["id"], "mediaProgress": list(user["progress"].values())})
        m = re.match(r"/api/items/([\w-]+)/(cover|file/(\d+))$", p)
        if not m or m.group(1) not in a.items or not a.can_see(user, a.items[m.group(1)]):
            return self.nope(404)
        if m.group(2) == "cover":
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(PNG)))
            self.end_headers()
            return self.wfile.write(PNG)
        data = a.files.get(m.group(3))
        if data is None:
            return self.nope(404)
        rng = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if rng:
            start = int(rng.group(1) or 0)
            end = min(int(rng.group(2)) if rng.group(2) else len(data) - 1, len(data) - 1)
            if start >= len(data):
                return self.nope(416)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            data = data[start:end + 1]
        else:
            self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_PATCH(self):
        a, p = self.abs, self.path
        user = a.user_for(self)
        m = re.match(r"/api/users/([\w-]+)$", p)
        if not user or user["type"] not in ("root", "admin") or not m or m.group(1) not in a.users:
            return self.nope(403)
        b, u = self.body(), a.users[m.group(1)]
        u["permissions"].update(b.get("permissions") or {})
        if "itemTagsSelected" in b:
            u["itemTagsSelected"] = b["itemTagsSelected"]
        u["isActive"] = b.get("isActive", u["isActive"])
        a.log.append(("PATCH", p, None))
        return self.send({"user": {"id": u["id"], "username": u["username"]}})

    def do_POST(self):
        a, p = self.abs, self.path
        b = self.body()
        a.log.append(("POST", p, None))
        if p == "/_test/forget-sessions":  # Audiobookshelf restarted
            a.sessions.clear()
            return self.send({"ok": True})
        if p == "/login":
            u = next((u for u in a.users.values() if u["username"] == b.get("username") and u["password"] == b.get("password")), None)
            if not u:
                return self.nope(401)
            tok = "acc-" + uuid.uuid4().hex
            a.tokens[tok] = u["id"]
            return self.send({"user": {"id": u["id"], "username": u["username"], "type": u["type"], "accessToken": tok}})
        user = a.user_for(self)
        if not user:
            return self.nope(401)
        if p == "/api/users":
            if user["type"] not in ("root", "admin"):
                return self.nope(403)
            if any(u["username"] == b["username"] for u in a.users.values()):
                return self.send("Username already taken", 400)
            uid = "u-" + uuid.uuid4().hex[:8]
            a.users[uid] = {"id": uid, "username": b["username"], "type": b.get("type", "user"), "password": b["password"],
                            "isActive": bool(b.get("isActive")), "permissions": {"accessAllTags": True, **(b.get("permissions") or {})},
                            "itemTagsSelected": b.get("itemTagsSelected") or [], "progress": {}}
            return self.send({"user": {"id": uid, "username": b["username"], "type": a.users[uid]["type"]}})
        if p == "/api/api-keys":
            if user["type"] not in ("root", "admin") or b.get("userId") not in a.users:
                return self.nope(400)
            a.key_n += 1
            key = f"key{a.key_n}-" + uuid.uuid4().hex
            a.tokens[key] = b["userId"]
            return self.send({"apiKey": {"apiKey": key, "id": f"k{a.key_n}", "name": b.get("name"), "userId": b["userId"]}})
        m = re.match(r"/api/items/([\w-]+)/play$", p)
        if m:
            item = a.items.get(m.group(1))
            if not item or not a.can_see(user, item):
                return self.nope(404)
            prog = user["progress"].get(item["id"]) or {}
            start, tracks, chapters = 0.0, [], []
            for t in item["tracks"]:
                tracks.append({"index": t["index"], "startOffset": start, "duration": t["duration"], "title": t["title"],
                               "contentUrl": f"/api/items/{item['id']}/file/{t['ino']}", "mimeType": "audio/wav"})
                chapters.append({"id": t["index"] - 1, "start": start, "end": start + t["duration"], "title": t["title"]})
                start += t["duration"]
            sid = uuid.uuid4().hex
            a.sessions[sid] = {"user": user["id"], "item": item["id"], "listened": 0}
            return self.send({"id": sid, "libraryItemId": item["id"], "displayTitle": item["title"], "displayAuthor": item["author"],
                              "duration": start, "currentTime": 0 if prog.get("isFinished") else prog.get("currentTime", 0),
                              "chapters": chapters, "audioTracks": tracks})
        m = re.match(r"/api/session/(\w+)/(sync|close)$", p)
        if m:
            s = a.sessions.get(m.group(1))
            if not s or s["user"] != user["id"]:
                return self.nope(404)
            item = a.items[s["item"]]
            ct, dur = float(b.get("currentTime", 0)), a.duration(item)
            s["listened"] += float(b.get("timeListened", 0))
            user["progress"][item["id"]] = {"libraryItemId": item["id"], "currentTime": ct, "duration": dur,
                                            "progress": min(1, ct / dur), "isFinished": ct >= dur - 1, "lastUpdate": int(time.time() * 1000)}
            if m.group(2) == "close":
                a.sessions.pop(m.group(1), None)
            return self.nope(200)
        return self.nope(404)


def serve(port=0, track_secs=12):
    Handler.abs = ABS(track_secs)
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, Handler.abs


if __name__ == "__main__":
    srv, _ = serve(int(sys.argv[1]) if len(sys.argv) > 1 else 13378, float(sys.argv[2]) if len(sys.argv) > 2 else 12)
    print("fake Audiobookshelf on", srv.server_address[1], flush=True)
    threading.Event().wait()
