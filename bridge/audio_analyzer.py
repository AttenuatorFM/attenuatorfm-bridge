"""Optional semaphore-capped 30fps PyAV 16-band FFT spectrum analyzer for Cast SSE."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Any

from bridge.config import is_safe_public_stream_url

try:
    import av  # type: ignore
    import numpy as np  # type: ignore
except ImportError:
    av = None
    np = None


SAMPLE_RATE = 44_100
FFT_SIZE = 1024
HOP_SIZE = 1470  # Exact 30.00 fps at 44.1 kHz
BANDS = 16


class StreamSpectrumAnalyzer:
    """Decodes an active live stream into a 14-second timestamped 30fps ring buffer."""

    def __init__(self, stream_url: str) -> None:
        self.stream_url = stream_url
        self._frames: deque[dict[str, Any]] = deque(maxlen=420)
        self._seq = 0
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def available(self) -> bool:
        return av is not None and np is not None

    def start(self) -> None:
        if not self.available or not is_safe_public_stream_url(self.stream_url):
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()

    def latest_since(self, since_seq: int, delay: float = 1.8) -> list[dict[str, Any]]:
        cutoff = time.time() - max(0.0, min(6.0, delay))
        with self._lock:
            return [f for f in self._frames if f["seq"] > since_seq and f["t"] <= cutoff]

    def wait_next_frame(self, last_seq: int, delay: float = 1.8, timeout: float = 0.5) -> dict[str, Any] | None:
        with self._cond:
            self._cond.wait(timeout=timeout)
            cutoff = time.time() - max(0.0, min(6.0, delay))
            for frame in self._frames:
                if frame["seq"] > last_seq and frame["t"] <= cutoff:
                    return frame
            return None

    def _run(self) -> None:
        if av is None or np is None:
            return
        window = np.hanning(FFT_SIZE).astype(np.float32)
        freqs = np.fft.rfftfreq(FFT_SIZE, 1.0 / SAMPLE_RATE)
        edges = np.geomspace(40.0, 16_000.0, BANDS + 1)
        band_masks = [(freqs >= edges[i]) & (freqs < edges[i + 1]) for i in range(BANDS)]
        pcm_buf = np.zeros(0, dtype=np.float32)

        try:
            container = av.open(self.stream_url, options={"reconnect": "1", "reconnect_streamed": "1"}, timeout=10.0)
            resampler = av.audio.resampler.AudioResampler(format="fltp", layout="mono", rate=SAMPLE_RATE)
            for frame in container.decode(audio=0):
                if self._stop.is_set():
                    break
                for out_frame in resampler.resample(frame):
                    chunk = out_frame.to_ndarray()[0].astype(np.float32)
                    pcm_buf = np.concatenate([pcm_buf, chunk])
                    while len(pcm_buf) >= max(FFT_SIZE, HOP_SIZE) and not self._stop.is_set():
                        segment = pcm_buf[:FFT_SIZE] * window
                        pcm_buf = pcm_buf[HOP_SIZE:]
                        mag = np.abs(np.fft.rfft(segment)) / (FFT_SIZE / 2.0)
                        bands: list[float] = []
                        for idx, mask in enumerate(band_masks):
                            val = float(np.mean(mag[mask])) if np.any(mask) else 0.0
                            db = 20.0 * math.log10(max(val, 1e-6)) + (idx * 1.1)
                            norm = max(0.0, min(1.0, (db + 58.0) / 48.0))
                            bands.append(round(norm, 3))
                        with self._cond:
                            self._seq += 1
                            self._frames.append({"seq": self._seq, "t": time.time(), "bands": bands})
                            self._cond.notify_all()
            container.close()
        except Exception:
            pass


class EQHub:
    def __init__(self, enabled: bool = True, max_streams: int = 4) -> None:
        self.enabled = enabled and (av is not None and np is not None)
        self.semaphore = threading.BoundedSemaphore(max(1, max_streams))
        self._analyzers: dict[str, StreamSpectrumAnalyzer] = {}
        self._lock = threading.Lock()

    def ensure_analyzer(self, speaker: str, stream_url: str) -> StreamSpectrumAnalyzer | None:
        if not self.enabled or not stream_url:
            return None
        with self._lock:
            existing = self._analyzers.get(speaker)
            if existing and existing.stream_url == stream_url:
                return existing
            if existing:
                existing.stop()
            analyzer = StreamSpectrumAnalyzer(stream_url)
            analyzer.start()
            self._analyzers[speaker] = analyzer
            return analyzer

    def stop_speaker(self, speaker: str | None = None) -> None:
        with self._lock:
            if speaker is None:
                for a in self._analyzers.values():
                    a.stop()
                self._analyzers.clear()
            elif speaker in self._analyzers:
                self._analyzers.pop(speaker).stop()
