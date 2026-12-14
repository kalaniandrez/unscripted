"""Tests for the listener: the hallucination filter, the voice gate, mic advice, and the HTTP server's guards.
No microphone or model needed. Run: python3 -m unittest discover tests
"""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import listener as L  # noqa: E402


def tone(seconds, amp=0.1):
    t = np.arange(int(seconds * L.SR)) / L.SR
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def silence(seconds):
    return np.zeros(int(seconds * L.SR), dtype=np.float32)


class Hallucinations(unittest.TestCase):
    def test_canned_outros_and_fillers(self):
        for t in ["Thanks for watching!", "you", "Gracias por ver el video.", "Mm.", "Subtitles by the Amara.org community"]:
            self.assertTrue(L.is_hallucination(t), t)

    def test_loops(self):
        self.assertTrue(L.is_hallucination("I think I think I think I think"))
        self.assertTrue(L.is_hallucination("and then the, and then the, and then the, and then the"))

    def test_vocabulary_read_back(self):
        vocab = "Weekly update, What I shipped, What broke, A number"
        self.assertTrue(L.is_hallucination("What I shipped, What broke, A number.", vocab))

    def test_real_speech_passes(self):
        for t in ["This week I shipped the new version of the app.", "Thank you all for being here today.",
                  "Then the upload broke, and I fixed it."]:
            self.assertFalse(L.is_hallucination(t), t)


class VoiceGate(unittest.TestCase):
    def test_silence_is_not_voice(self):
        self.assertFalse(L.has_voice(L.voiced_frames(silence(2), 0.006)))

    def test_a_steady_sound_is_voice(self):
        self.assertTrue(L.has_voice(L.voiced_frames(tone(1), 0.006)))

    def test_short_clicks_are_not_voice(self):
        a = silence(2)
        for start in range(0, len(a) - 1000, int(0.3 * L.SR)):
            a[start:start + 960] = 0.2   # 60 ms bursts: never 150 ms in a row
        self.assertFalse(L.has_voice(L.voiced_frames(a, 0.006)))

    def test_pause_cut_lands_in_the_pause(self):
        a = np.concatenate([tone(1), silence(0.7), tone(1)])
        cut = L.pause_cut(L.voiced_frames(a, 0.006))
        self.assertIsNotNone(cut)
        self.assertTrue(int(1.0 * L.SR / L.FRAME) <= cut <= int(1.7 * L.SR / L.FRAME), cut)

    def test_no_cut_for_a_short_pause_or_trailing_silence(self):
        self.assertIsNone(L.pause_cut(L.voiced_frames(np.concatenate([tone(1), silence(0.3), tone(1)]), 0.006)))
        self.assertIsNone(L.pause_cut(L.voiced_frames(np.concatenate([tone(1), silence(1.5)]), 0.006)))


class MicAdvice(unittest.TestCase):
    def test_good(self):
        self.assertEqual(L.mic_verdict(-20, -60, -6, 0)[0][0], "ok")

    def test_clipping(self):
        v = L.mic_verdict(-10, -60, -0.5, 100)
        self.assertEqual(v[0][0], "bad")
        self.assertIn("Clipping", v[0][1])

    def test_quiet(self):
        self.assertTrue(any("Very quiet" in m for _, m in L.mic_verdict(-45, -70, -30, 0)))

    def test_noisy_room(self):
        msgs = [m for _, m in L.mic_verdict(-25, -35, -10, 0)]
        self.assertTrue(any("background noise" in m for m in msgs))
        self.assertTrue(any("almost as loud" in m for m in msgs))


class StubListener:
    """Stands in for the real listener: no microphone, no model."""
    ready, error, listening, mic_name, file, gain, manual_threshold, test_wav = True, "", False, "stub", None, 1.0, None, b""

    def mics(self):
        return [{"id": 0, "name": "Stub mic", "default": True}]

    def start(self, mic=None, vocabulary="", language=None):
        self.listening = True
        return {"ok": True, "mic": "stub", "language": language}

    def stop(self):
        self.listening = False
        return {"ok": True}

    def set_monitor(self, mic, on):
        return {"ok": True}

    def record_test(self, seconds):
        return {"ok": True, "seconds": seconds}

    def set_echo(self, on):
        return {"ok": True, "echo": bool(on)}

    def adjust(self, gain=None, threshold="same"):
        return {"ok": True, "gain": gain}


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.takes = Path(cls.tmp.name) / "takes"
        cls.srv = L.make_server(StubListener(), L.Broadcast(), port=0, takes=cls.takes)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        if data is not None:
            h["Content-Type"] = "application/json"
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = (r.status, r.getheader("Content-Type") or "", r.read())
        c.close()
        return out

    def test_ping(self):
        status, kind, body = self.req("GET", "/api/ping")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])

    def test_other_hosts_are_refused(self):
        self.assertEqual(self.req("GET", "/api/ping", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.req("GET", "/api/ping", headers={"Host": f"127.0.0.1:{self.port + 1}"})[0], 403)

    def test_other_origins_are_refused(self):
        self.assertEqual(self.req("POST", "/api/stop", {}, {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.req("GET", "/api/mics", headers={"Origin": "null"})[0], 403)
        self.assertEqual(self.req("POST", "/api/stop", {}, {"Origin": f"http://127.0.0.1:{self.port}"})[0], 200)

    def test_serves_the_page_and_talks_only(self):
        status, kind, body = self.req("GET", "/")
        self.assertEqual((status, kind.split(";")[0]), (200, "text/html"))
        self.assertIn(b"Unscripted", body)
        self.assertEqual(self.req("GET", "/talks/example.js")[0], 200)
        self.assertEqual(self.req("GET", "/core.js")[0], 200)
        for path in ["/listener.py", "/../listener.py", "/%2e%2e/listener.py", "/talks/../listener.py",
                     "/.git/config", "/tests/test_listener.py", "/README.md", "/talks/nope.js"]:
            self.assertEqual(self.req("GET", path)[0], 404, path)

    def test_save_writes_a_take(self):
        status, _, body = self.req("POST", "/api/save", {"talk": "my-talk", "txt": "hello", "json": {"a": 1}})
        self.assertEqual(status, 200)
        stamp = json.loads(body)["stamp"]
        self.assertEqual((self.takes / "my-talk" / f"{stamp}.txt").read_text(), "hello")
        self.assertEqual(json.loads((self.takes / "my-talk" / f"{stamp}.json").read_text()), {"a": 1})

    def test_save_refuses_bad_names(self):
        for talk in ["../escape", "My Talk", "", "a/b"]:
            self.assertEqual(self.req("POST", "/api/save", {"talk": talk, "txt": "x"})[0], 400, talk)

    def test_bad_input_is_a_400(self):
        self.assertEqual(self.req("POST", "/api/settings", {"gain": "loud"})[0], 400)
        self.assertEqual(self.req("POST", "/api/stop", b"{not json")[0], 400)
        self.assertEqual(self.req("POST", "/api/stop", [1, 2])[0], 400)

    def test_listen_passes_a_clean_language(self):
        _, _, body = self.req("POST", "/api/listen", {"mic": None, "vocabulary": "x", "language": "pt-BR"})
        self.assertEqual(json.loads(body)["language"], "pt")
        _, _, body = self.req("POST", "/api/listen", {"language": "<script>"})
        self.assertIsNone(json.loads(body)["language"])

    def test_events_stream_starts_with_the_state(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/api/events", headers={"Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse()
        self.assertEqual(r.getheader("Content-Type"), "text/event-stream")
        first = r.fp.readline().decode()
        self.assertTrue(first.startswith("data: "))
        self.assertEqual(json.loads(first[6:])["type"], "state")
        c.close()


if __name__ == "__main__":
    unittest.main()
