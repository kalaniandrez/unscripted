#!/usr/bin/env python3
"""Unscripted listener: live, local speech-to-text for the teleprompter page.

It listens to your Mac's microphone, transcribes with Whisper (large-v3-turbo on MLX, Apple Silicon) and streams
the text to the page over Server-Sent Events. Nothing leaves the Mac: it serves only on 127.0.0.1, accepts requests
only from its own page, calls no cloud service, and turns itself off after 20 minutes with no page open.

  python3 listener.py                    # then open http://127.0.0.1:4492/?talk=example
  python3 listener.py --language es      # Whisper language code (default: en)
  python3 listener.py --file talk.wav    # no microphone: reads a 16 kHz mono wav as if live (for testing)

API (127.0.0.1 only, JSON):
  GET  /api/ping       model ready, listening, mic
  GET  /api/mics       input devices
  GET  /api/events     live text (SSE): partial, final, level, state, test
  POST /api/listen     {"mic": index or null, "vocabulary": "...", "language": "en" or null}
  POST /api/stop
  POST /api/monitor    {"mic": index or null, "on": true}     the mic sheet is open: show levels
  POST /api/test       {"seconds": 5}                         record a short test and judge it
  GET  /api/test.wav   that test, to play back
  POST /api/echo       {"on": true}                           hear yourself live (headphones)
  POST /api/settings   {"gain": 1.0, "threshold": null}
  POST /api/save       {"talk": "example", "txt": "...", "json": {...}}  writes takes/<talk>/<stamp>.txt and .json
  GET  /, /<file>, /talks/<name>.js   the page and its files, nothing else
"""
import argparse
import io
import json
import os
import queue
import re
import threading
import time
import wave
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import numpy as np

ROOT = Path(__file__).resolve().parent
SR = 16000                      # samples per second
FRAME = 480                     # 30 ms frames for the voice gate
VERSION = int(os.path.getmtime(__file__))   # the Mac app compares this to restart a listener running old code
MODEL = os.environ.get("UNSCRIPTED_MODEL", "mlx-community/whisper-large-v3-turbo")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".png": "image/png", ".gif": "image/gif", ".svg": "image/svg+xml", ".json": "application/json",
         ".txt": "text/plain; charset=utf-8"}
NAME = re.compile(r"[a-z0-9-]{1,40}")

# ---------- what Whisper makes up in silence ----------
# Whisper was trained on subtitled video, so silence or noise often comes back as an outro or a filler word.
CANNED = {
    "thanks for watching", "thank you for watching", "thank you", "thanks", "you", "bye", "subscribe",
    "please subscribe", "like and subscribe", "subtitles by the amaraorg community", "music", "applause",
    "gracias por ver el video", "gracias por ver el vídeo", "gracias por ver", "suscríbete al canal", "suscribete al canal",
    "no olvides suscribirte", "gracias", "subtítulos realizados por la comunidad de amaraorg",
    "subtítulos por la comunidad de amaraorg", "música", "aplausos", "adiós", "chao",
    "y", "e", "o", "a", "eh", "ah", "uh", "um", "mm", "mmm", "hmm",
}


def _norm(s):
    return re.sub(r"[^\w ]", "", s.lower()).strip()


def is_hallucination(text, vocabulary=""):
    """True when the text looks invented by Whisper: a canned outro, a loop, or the vocabulary read back."""
    t = text.strip()
    if not t:
        return True
    words = t.split()
    if len(words) < 4 and _norm(t) in CANNED:
        return True
    if len(words) >= 6 and len({_norm(w) for w in words}) / len(words) < 0.25:
        return True
    # a loop: the same 2 to 4 words three or more times in a row
    ws = [_norm(w) for w in words if _norm(w)]
    for n in (2, 3, 4):
        for i in range(0, max(0, len(ws) - 3 * n + 1)):
            g = ws[i:i + n]
            if ws[i + n:i + 2 * n] == g and ws[i + 2 * n:i + 3 * n] == g:
                return True
    # sentences end at . ! ? followed by a space (so "amara.org" stays whole)
    sentences = {_norm(s) for s in re.split(r"[.!?]+(?:\s+|$)|\n+", t) if _norm(s)}
    if sentences and sentences <= CANNED:
        return True
    # with no voice, the model sometimes returns the vocabulary list it was given
    vocab = {_norm(x) for x in vocabulary.split(",") if _norm(x)}
    chunks = [_norm(x) for x in re.split(r"[,.]", t) if _norm(x)]
    if len(chunks) >= 3 and sum(1 for x in chunks if x in vocab) / len(chunks) > 0.6:
        return True
    return False


def voiced_frames(audio, threshold):
    """One bool per 30 ms frame: is its loudness (RMS) above the threshold."""
    if len(audio) < FRAME:
        return np.zeros(0, dtype=bool)
    frames = audio[: len(audio) // FRAME * FRAME].reshape(-1, FRAME)
    return np.sqrt(np.mean(frames ** 2, axis=1)) > threshold


def has_voice(voiced):
    """The voice gate: at least 0.3 s of voiced frames and one unbroken stretch of 150 ms. Without it, Whisper hears nothing."""
    if voiced.sum() < 10:
        return False
    run = best = 0
    for v in voiced:
        run = run + 1 if v else 0
        best = max(best, run)
    return best >= 5


def pause_cut(voiced, min_pause=17):
    """Where to close a sentence: the middle of the last pause of 0.5 s or more that has voice before and after it.
    Returns a frame index, or None."""
    cut, run = None, 0
    for i, v in enumerate(voiced):
        if not v:
            run += 1
            continue
        if run >= min_pause and voiced[: i - run].any():
            cut = i - run // 2
        run = 0
    return cut


def mic_verdict(voice_db, floor_db, peak_db, clipped):
    """Plain advice from a short test recording: [["ok" | "warn" | "bad", message], ...]."""
    out = []
    if peak_db >= -1.0 or clipped > 20:
        out.append(["bad", "Clipping: lower the mic's gain or move back a little."])
    if voice_db < -40:
        out.append(["bad", "Very quiet: move closer to the mic or raise the input volume."])
    elif voice_db < -30:
        out.append(["warn", "A bit quiet: move a little closer or raise the input volume."])
    if floor_db > -45:
        out.append(["warn", "There is background noise (a fan, AC, the street). Turn it off if you can."])
    if voice_db - floor_db < 15 and voice_db >= -40:
        out.append(["warn", "The noise is almost as loud as your voice: the listener may get confused."])
    if not out:
        out.append(["ok", "Sounds good. Ready to record."])
    return out


# ---------- sending events to every open page ----------
class Broadcast:
    def __init__(self):
        self.clients, self.lock = [], threading.Lock()

    def join(self):
        q = queue.Queue(maxsize=500)
        with self.lock:
            self.clients.append(q)
        return q

    def leave(self, q):
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)

    def send(self, ev):
        data = json.dumps(ev, ensure_ascii=False)
        with self.lock:
            for q in list(self.clients):
                try:
                    q.put_nowait(data)
                except queue.Full:
                    pass

    def count(self):
        with self.lock:
            return len(self.clients)


# ---------- the listener ----------
class Listener:
    def __init__(self, events, file=None, language="en", takes=None):
        self.events = events
        self.file = file
        self.language = language or None
        self.takes = Path(takes) if takes else ROOT / "takes"
        self.ready = False
        self.error = ""
        self.listening = False
        self.mic_name = ""
        self.vocab = ""
        self.t0 = 0.0                  # when listening started (time.time)
        self.lock = threading.Lock()
        self.audio = np.zeros(0, dtype=np.float32)   # audio not yet confirmed as a sentence
        self.audio_t0 = 0.0            # seconds since t0 where self.audio starts
        self.stream = None
        self.stream_mic = "none"
        self.log = None                # a jsonl of every final sentence, in case the page closes
        self.floor = 0.004             # background noise estimate (from the last ~6 s)
        self.levels = []
        self.monitor = False           # the mic sheet is open
        self.gain = 1.0                # input volume, for the listener only
        self.manual_threshold = None   # sensitivity set by hand; None = automatic
        self.test = None
        self.test_wav = b""
        self.echo, self.echo_q = None, None
        self.mlx_lock = threading.Lock()
        threading.Thread(target=self._load, daemon=True).start()

    # the model loads once, warmed up with a second of silence so the first sentence is quick
    def _load(self):
        try:
            import mlx_whisper
            self.mlx = mlx_whisper
            self.mlx.transcribe(np.zeros(SR, dtype=np.float32), path_or_hf_repo=MODEL, language=self.language,
                                verbose=None, condition_on_previous_text=False)
            self.ready = True
            self.events.send({"type": "state", "ready": True})
        except Exception as e:  # noqa: BLE001
            self.error = f"couldn't load the model: {e}"
            self.events.send({"type": "state", "ready": False, "error": self.error})

    def mics(self):
        try:
            import sounddevice as sd
            try:
                default = sd.query_devices(kind="input")["index"]
            except Exception:  # noqa: BLE001
                default = None
            return [{"id": i, "name": d["name"], "default": i == default}
                    for i, d in enumerate(sd.query_devices()) if d.get("max_input_channels", 0) > 0]
        except Exception as e:  # noqa: BLE001
            return [{"id": None, "name": f"no access to the microphone: {e}", "default": True}]

    # ---------- the microphone: open while listening or while the mic sheet is open ----------
    def _open(self, mic):
        if self.file:
            return
        if self.stream is not None and self.stream_mic == mic:
            return
        self._close()
        import sounddevice as sd
        self.stream = sd.InputStream(samplerate=SR, channels=1, dtype="float32", device=mic, blocksize=1600, callback=self._incoming)
        self.stream.start()
        self.stream_mic = mic
        info = sd.query_devices(mic) if mic is not None else sd.query_devices(kind="input")
        self.mic_name = info["name"]

    def _close(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:  # noqa: BLE001
                pass
        self.stream, self.stream_mic = None, "none"
        self.set_echo(False)

    def _maybe_close(self):
        if not (self.listening or self.monitor):
            self._close()

    def start(self, mic=None, vocabulary="", language=None):
        with self.lock:
            if self.listening:
                return {"ok": True, "already": True}
            if language:
                self.language = language
            self.vocab = vocabulary.strip()[:900]
            self.audio = np.zeros(0, dtype=np.float32)
            self.audio_t0 = 0.0
            self.t0 = time.time()
            (self.takes / "_live").mkdir(parents=True, exist_ok=True)
            self.log = self.takes / "_live" / f"{datetime.now():%Y%m%d-%H%M%S}.jsonl"
            self.listening = True
        if self.file:
            threading.Thread(target=self._read_file, daemon=True).start()
            self.mic_name = f"file: {Path(self.file).name}"
        else:
            try:
                self._open(mic)
            except Exception as e:  # noqa: BLE001
                self.listening = False
                return {"ok": False, "error": f"couldn't open the microphone: {e}. On the Mac: System Settings > Privacy & Security > "
                                             "Microphone, and turn on the app that started the listener (Terminal or Unscripted)."}
        threading.Thread(target=self._work, daemon=True).start()
        self.events.send({"type": "state", "listening": True, "mic": self.mic_name, "ready": self.ready})
        return {"ok": True, "mic": self.mic_name}

    def stop(self):
        with self.lock:
            self.listening = False
        self._maybe_close()
        self.events.send({"type": "state", "listening": False})
        return {"ok": True}

    # ---------- testing the mic ----------
    def set_monitor(self, mic, on):
        self.monitor = bool(on)
        if self.monitor and not self.listening:
            try:
                self._open(mic)
            except Exception as e:  # noqa: BLE001
                self.monitor = False
                return {"ok": False, "error": f"couldn't open the microphone: {e}"}
        if not self.monitor:
            self.set_echo(False)
            self._maybe_close()
        return {"ok": True, "mic": self.mic_name}

    def adjust(self, gain=None, threshold="same"):
        if gain is not None:
            self.gain = float(min(4.0, max(0.25, gain)))
        if threshold != "same":
            self.manual_threshold = None if threshold is None else float(min(0.3, max(0.0005, threshold)))
        return {"ok": True, "gain": self.gain, "threshold": self.manual_threshold}

    def record_test(self, seconds):
        if self.listening:
            return {"ok": False, "error": "Pause first: the test uses the same microphone."}
        if self.stream is None and not self.file:
            return {"ok": False, "error": "Open the mic sheet first."}
        seconds = int(min(10, max(3, seconds)))
        with self.lock:
            self.test = {"until": seconds * SR, "chunks": []}
        self.events.send({"type": "test", "phase": "recording", "seconds": seconds})
        return {"ok": True, "seconds": seconds}

    def _finish_test(self, a):
        frames = a[: len(a) // FRAME * FRAME].reshape(-1, FRAME)
        rms = np.sqrt(np.mean(frames ** 2, axis=1)) + 1e-9
        db = lambda x: round(20 * float(np.log10(max(float(x), 1e-9))), 1)  # noqa: E731
        voice_db, floor_db = db(np.percentile(rms, 90)), db(np.percentile(rms, 10))
        peak_db = db(np.max(np.abs(a)) if len(a) else 0)
        clipped = int(np.sum(np.abs(a) > 0.98))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())
        self.test_wav = buf.getvalue()
        self.events.send({"type": "test", "phase": "recorded", "voice_db": voice_db, "floor_db": floor_db, "peak_db": peak_db,
                          "verdict": mic_verdict(voice_db, floor_db, peak_db, clipped)})
        if self.ready:
            try:
                text = " ".join(s["text"].strip() for s in self._transcribe(a)).strip()
                if is_hallucination(text, self.vocab):
                    text = ""
            except Exception as e:  # noqa: BLE001
                text = f"(couldn't transcribe it: {e})"
            self.events.send({"type": "test", "phase": "text", "text": text or "(nothing understood: talk closer to the mic)"})

    # hear yourself live through headphones
    def set_echo(self, on):
        if not on:
            self.echo_q = None
            if self.echo is not None:
                try:
                    self.echo.stop()
                    self.echo.close()
                except Exception:  # noqa: BLE001
                    pass
            self.echo = None
            return {"ok": True, "echo": False}
        if self.stream is None:
            return {"ok": False, "error": "Open the mic sheet first."}
        import sounddevice as sd
        self.echo_q = queue.Queue(maxsize=8)

        def out(buffer, frames, t, status):
            q = self.echo_q
            try:
                d = q.get_nowait() if q else None
            except queue.Empty:
                d = None
            buffer[:] = 0
            if d is not None:
                k = min(len(d), frames)
                buffer[:k, 0] = d[:k]
        self.echo = sd.OutputStream(samplerate=SR, channels=1, dtype="float32", blocksize=1600, callback=out)
        self.echo.start()
        return {"ok": True, "echo": True}

    def threshold(self):
        return self.manual_threshold if self.manual_threshold is not None else max(0.006, self.floor * 3.0)

    def _incoming(self, data, frames, t, status):  # the sounddevice callback
        mono = np.clip(data[:, 0] * self.gain, -1.0, 1.0).astype(np.float32)
        if self.listening:
            with self.lock:
                self.audio = np.concatenate([self.audio, mono])
        test = self.test
        if test is not None:
            test["chunks"].append(mono)
            if sum(len(x) for x in test["chunks"]) >= test["until"]:
                self.test = None
                a = np.concatenate(test["chunks"])[: test["until"]]
                threading.Thread(target=self._finish_test, args=(a,), daemon=True).start()
        q = self.echo_q
        if q is not None:
            try:
                q.put_nowait(mono.copy())
            except queue.Full:
                pass
        level = float(np.sqrt(np.mean(mono ** 2))) if len(mono) else 0.0
        self.levels.append(level)
        if len(self.levels) > 60:
            self.levels.pop(0)
        if len(self.levels) >= 10:
            self.floor = float(np.percentile(self.levels, 15))
        peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
        self.events.send({"type": "level", "n": round(level, 4), "p": round(peak, 4), "u": round(self.threshold(), 4)})

    def _read_file(self):
        with wave.open(self.file, "rb") as w:
            if w.getframerate() != SR or w.getnchannels() != 1:
                self.events.send({"type": "state", "error": "the file must be a 16 kHz mono wav"})
                return
            raw = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        step = 1600
        for i in range(0, len(raw), step):
            if not self.listening:
                return
            self._incoming(raw[i:i + step].reshape(-1, 1), step, None, None)
            time.sleep(step / SR)
        time.sleep(2.0)
        self._incoming(np.zeros((SR * 2, 1), dtype=np.float32), SR * 2, None, None)   # trailing silence closes the last sentence

    def _transcribe(self, a):
        with self.mlx_lock:
            r = self.mlx.transcribe(a, path_or_hf_repo=MODEL, language=self.language, verbose=None, temperature=0.0,
                                    condition_on_previous_text=False, initial_prompt=self.vocab or None,
                                    no_speech_threshold=0.6, compression_ratio_threshold=2.4)
        return [s for s in r.get("segments", []) if s.get("no_speech_prob", 0) < 0.8]

    def _emit(self, kind, text, t_start, t_end):
        text = re.sub(r"\s+", " ", text).strip()
        if is_hallucination(text, self.vocab):
            return
        ev = {"type": kind, "text": text, "t": round(t_start, 2), "t_end": round(t_end, 2),
              "time": datetime.fromtimestamp(self.t0 + t_start).isoformat(timespec="seconds")}
        self.events.send(ev)
        if kind == "final" and self.log:
            with open(self.log, "a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")

    def _drop(self, n, base):
        """Forget the first n samples of the pending audio."""
        with self.lock:
            self.audio = self.audio[n:]
            self.audio_t0 = base + n / SR

    def _work(self):
        while not self.ready and self.listening:
            time.sleep(0.2)
        last_partial = ""
        while self.listening:
            time.sleep(0.35)
            with self.lock:
                a = self.audio.copy()
                base = self.audio_t0
            dur = len(a) / SR
            if dur < 1.0:
                continue
            voiced = voiced_frames(a, self.threshold())
            if not has_voice(voiced):
                if dur > 3.0:   # silence or stray noise: dropped without going through Whisper, except the last 0.5 s
                    with self.lock:
                        cut = len(self.audio) - int(0.5 * SR)
                        if cut > 0:
                            self.audio = self.audio[cut:]
                            self.audio_t0 += cut / SR
                continue
            quiet_end = not voiced[-20:].any() if len(voiced) >= 20 else False   # 0.6 s of quiet at the end
            # a pause of 0.5 s or more in the middle, with voice before and after: confirm the sentence up to it
            cut = pause_cut(voiced)
            if cut is not None:
                head = a[: cut * FRAME]
                if not has_voice(voiced[:cut]):      # only noise before the pause: drop it
                    self._drop(len(head), base)
                    continue
                try:
                    segs = self._transcribe(head)
                except Exception as e:  # noqa: BLE001
                    self.events.send({"type": "state", "error": f"listener: {e}"})
                    time.sleep(1.0)
                    continue
                text = " ".join(s["text"].strip() for s in segs).strip()
                if text:
                    self._emit("final", text, base, base + len(head) / SR)
                self._drop(len(head), base)
                last_partial = ""
                continue
            try:
                segs = self._transcribe(a)
            except Exception as e:  # noqa: BLE001
                self.events.send({"type": "state", "error": f"listener: {e}"})
                time.sleep(1.0)
                continue
            text = " ".join(s["text"].strip() for s in segs).strip()
            if quiet_end or dur > 13.0:   # a pause, or 13 s with no pause: confirm all of it (or drop it if it was noise)
                if text:
                    self._emit("final", text, base, base + dur)
                self._drop(len(a), base)
                last_partial = ""
                continue
            if dur > 9.0 and len(segs) >= 2:
                # a long sentence with no pause: confirm the segments that ended more than 2 s ago
                done = [s for s in segs if s["end"] < dur - 2.0]
                if done:
                    end = done[-1]["end"]
                    self._emit("final", " ".join(s["text"].strip() for s in done), base, base + end)
                    self._drop(int(end * SR), base)
                    last_partial = ""
                    continue
            if text and text != last_partial:
                last_partial = text
                self._emit("partial", text, base, base + dur)


# ---------- the HTTP server ----------
def make_server(listener, events, port=4492, root=ROOT, takes=None):
    """The listener's HTTP server on 127.0.0.1. Only its own page (same host and port) may call it.
    port=0 picks a free port (the tests use that)."""
    root = Path(root).resolve()
    takes = Path(takes) if takes else root / "takes"

    class Handler(BaseHTTPRequestHandler):
        server_version = "unscripted/1"

        def log_message(self, fmt, *args):  # keep the terminal quiet
            pass

        def _hosts(self):
            p = self.server.server_address[1]
            return (f"127.0.0.1:{p}", f"localhost:{p}")

        def _host_ok(self):
            return (self.headers.get("Host") or "") in self._hosts()

        def _origin(self):
            o = self.headers.get("Origin")
            return o if o in {f"http://{h}" for h in self._hosts()} else None

        def _json(self, code, body):
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            o = self._origin()
            if o:
                self.send_header("Access-Control-Allow-Origin", o)
                self.send_header("Vary", "Origin")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):
            o = self._origin()
            self.send_response(204 if o else 403)
            if o:
                self.send_header("Access-Control-Allow-Origin", o)
                self.send_header("Access-Control-Allow-Methods", "GET, POST")
                self.send_header("Access-Control-Allow-Headers", "content-type")
            self.end_headers()

        def do_GET(self):
            if not self._host_ok():
                return self._json(403, {"error": "host"})
            if self.headers.get("Origin") and not self._origin():
                return self._json(403, {"error": "origin"})
            path = self.path.split("?")[0]
            if path == "/api/ping":
                return self._json(200, {"ok": True, "ready": listener.ready, "error": listener.error, "listening": listener.listening,
                                        "mic": listener.mic_name, "model": MODEL, "file": bool(listener.file),
                                        "gain": listener.gain, "threshold": listener.manual_threshold, "version": VERSION})
            if path == "/api/mics":
                return self._json(200, {"mics": listener.mics()})
            if path == "/api/test.wav":
                data = listener.test_wav or b""
                self.send_response(200 if data else 404)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if path == "/api/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                o = self._origin()
                if o:
                    self.send_header("Access-Control-Allow-Origin", o)
                self.end_headers()
                q = events.join()
                try:
                    first = {"type": "state", "ready": listener.ready, "listening": listener.listening,
                             "mic": listener.mic_name, "error": listener.error}
                    self.wfile.write(f"data: {json.dumps(first, ensure_ascii=False)}\n\n".encode())
                    self.wfile.flush()
                    while True:
                        try:
                            self.wfile.write(f"data: {q.get(timeout=15)}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": still here\n\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    events.leave(q)
                return
            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            # the page's own files: top-level files and talks/<name>.js, nothing else
            name = unquote(path).lstrip("/") or "index.html"
            parts = name.split("/")
            ok = (len(parts) == 1 or (len(parts) == 2 and parts[0] in ("talks", "docs"))) and \
                all(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", x) for x in parts) and Path(name).suffix in TYPES
            f = (root / name).resolve()
            if not ok or root not in f.parents or not f.is_file():
                return self._json(404, {"error": "not found"})
            data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", TYPES[f.suffix])
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if not self._host_ok():
                return self._json(403, {"error": "host"})
            if self.headers.get("Origin") and not self._origin():
                return self._json(403, {"error": "origin"})
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(min(length, 5_000_000)) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"error": "json"})
            try:
                return self._post(self.path.split("?")[0], body)
            except (TypeError, ValueError):
                return self._json(400, {"error": "bad value"})

        def _post(self, path, body):
            mic = body.get("mic")
            mic = int(mic) if isinstance(mic, (int, float)) or (isinstance(mic, str) and mic.isdigit()) else None
            if path == "/api/listen":
                lang = str(body.get("language") or "").split("-")[0].lower()   # "pt-BR" -> "pt"
                lang = lang if re.fullmatch(r"[a-z]{2,3}", lang) else None
                return self._json(200, listener.start(mic, str(body.get("vocabulary") or ""), lang))
            if path == "/api/stop":
                return self._json(200, listener.stop())
            if path == "/api/monitor":
                return self._json(200, listener.set_monitor(mic, body.get("on", True)))
            if path == "/api/test":
                return self._json(200, listener.record_test(int(body.get("seconds") or 5)))
            if path == "/api/echo":
                return self._json(200, listener.set_echo(bool(body.get("on"))))
            if path == "/api/settings":
                g = body.get("gain")
                th = body["threshold"] if "threshold" in body else "same"
                return self._json(200, listener.adjust(float(g) if g is not None else None, th))
            if path == "/api/save":
                talk = str(body.get("talk") or "")
                if not NAME.fullmatch(talk):
                    return self._json(400, {"error": "talk"})
                folder = takes / talk
                folder.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                (folder / f"{stamp}.txt").write_text(str(body.get("txt") or ""), encoding="utf-8")
                (folder / f"{stamp}.json").write_text(json.dumps(body.get("json") or {}, ensure_ascii=False, indent=1), encoding="utf-8")
                return self._json(200, {"ok": True, "folder": str(folder), "stamp": stamp})
            return self._json(404, {"error": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def main():
    ap = argparse.ArgumentParser(description="Unscripted's local listener: live speech-to-text on your Mac")
    ap.add_argument("--port", type=int, default=4492)
    ap.add_argument("--language", default="en", help="Whisper language code, e.g. en, es, pt, fr (default: en)")
    ap.add_argument("--file", help="a 16 kHz mono wav to read as if it were the microphone (for testing)")
    a = ap.parse_args()
    events = Broadcast()
    listener = Listener(events, a.file, a.language)
    server = make_server(listener, events, a.port)

    # turn off after 20 minutes with no page open and nothing being heard (the model holds ~1.6 GB of memory)
    def idle_watch():
        idle = 0
        while True:
            time.sleep(30)
            idle = 0 if (events.count() or listener.listening) else idle + 30
            if idle >= 20 * 60:
                print("20 minutes unused: turning off", flush=True)
                server.shutdown()
                return
    threading.Thread(target=idle_watch, daemon=True).start()
    print(f"Unscripted is listening at http://127.0.0.1:{a.port}/?talk=example  (Ctrl-C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        listener.stop()


if __name__ == "__main__":
    main()
