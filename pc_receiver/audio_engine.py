"""
WifiMic PC Audio Engine
-----------------------
Low-latency jitter buffer + real-time audio output to Windows Virtual Microphone
(VB-CABLE) or any selected playback device via sounddevice (PortAudio/WASAPI).
"""

from collections import deque
import threading
import time
from typing import Callable, Dict, List, Optional

import numpy as np

try:
    import sounddevice as sd
except ImportError:
    sd = None


DEFAULT_SAMPLE_RATE = 48000
DEFAULT_CHANNELS = 1
DEFAULT_BLOCKSIZE = 480  # 10 ms at 48 kHz


class AudioJitterBuffer:
    """Thread-safe low-latency PCM jitter buffer (Int16 -> Float32)."""

    def __init__(
        self,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        target_ms: int = 30,
        max_ms: int = 120,
    ) -> None:
        self.sample_rate = sample_rate
        self.target_samples = max(480, int(sample_rate * target_ms / 1000))
        self.max_samples = max(self.target_samples * 2, int(sample_rate * max_ms / 1000))

        self._lock = threading.Lock()
        self._chunks: deque[np.ndarray] = deque()
        self._buffered_samples = 0
        self._primed = False

        self.underruns = 0
        self.overruns = 0
        self.packets_in = 0
        self.last_packet_time = 0.0

    def set_latency_ms(self, target_ms: int) -> None:
        with self._lock:
            clamped = max(10, min(100, int(target_ms)))
            self.target_samples = max(480, int(self.sample_rate * clamped / 1000))
            self.max_samples = max(self.target_samples * 3, int(self.sample_rate * 0.15))

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._buffered_samples = 0
            self._primed = False

    def push_pcm16(self, pcm_bytes: bytes, input_sample_rate: int = DEFAULT_SAMPLE_RATE) -> float:
        """Push little-endian 16-bit mono PCM bytes. Returns peak level [0.0, 1.0]."""
        if not pcm_bytes or len(pcm_bytes) < 2:
            return 0.0

        usable_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
        samples = np.frombuffer(pcm_bytes[:usable_len], dtype="<i2").astype(np.float32) / 32768.0

        if input_sample_rate > 0 and input_sample_rate != self.sample_rate:
            samples = self._resample_linear(samples, input_sample_rate, self.sample_rate)

        peak = float(np.max(np.abs(samples))) if samples.size else 0.0

        with self._lock:
            self._chunks.append(samples)
            self._buffered_samples += samples.size
            self.packets_in += 1
            self.last_packet_time = time.monotonic()

            while self._buffered_samples > self.max_samples and self._chunks:
                dropped = self._chunks.popleft()
                self._buffered_samples -= dropped.size
                self.overruns += 1

            if not self._primed and self._buffered_samples >= self.target_samples:
                self._primed = True

        return peak

    def pop_samples(self, num_samples: int) -> np.ndarray:
        """Pop exactly `num_samples` float32 samples for the audio callback."""
        out = np.zeros(num_samples, dtype=np.float32)
        with self._lock:
            if not self._primed:
                return out

            if self._buffered_samples < num_samples:
                self.underruns += 1
                self._primed = False
                filled = 0
                while self._chunks and filled < num_samples:
                    chunk = self._chunks.popleft()
                    take = min(chunk.size, num_samples - filled)
                    out[filled : filled + take] = chunk[:take]
                    filled += take
                    self._buffered_samples -= chunk.size
                return out

            filled = 0
            while filled < num_samples and self._chunks:
                chunk = self._chunks[0]
                needed = num_samples - filled
                if chunk.size <= needed:
                    self._chunks.popleft()
                    out[filled : filled + chunk.size] = chunk
                    filled += chunk.size
                    self._buffered_samples -= chunk.size
                else:
                    out[filled : filled + needed] = chunk[:needed]
                    self._chunks[0] = chunk[needed:]
                    filled += needed
                    self._buffered_samples -= needed

        return out

    @property
    def buffered_ms(self) -> float:
        with self._lock:
            return (self._buffered_samples / self.sample_rate) * 1000.0

    @staticmethod
    def _resample_linear(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
        if samples.size == 0 or src_rate == dst_rate:
            return samples
        dst_len = max(1, int(round(samples.size * dst_rate / src_rate)))
        x_old = np.linspace(0.0, 1.0, num=samples.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=dst_len, endpoint=False)
        return np.interp(x_new, x_old, samples).astype(np.float32)


def list_output_devices() -> List[Dict[str, object]]:
    """Return available audio output devices, prioritizing standard VB-CABLE Input [WASAPI]."""
    if sd is None:
        return []

    devices = sd.query_devices()
    hostapis = sd.query_hostapis()
    results: List[Dict[str, object]] = []

    for idx, dev in enumerate(devices):
        if dev.get("max_output_channels", 0) <= 0:
            continue
        api_name = hostapis[dev["hostapi"]]["name"] if dev["hostapi"] < len(hostapis) else ""
        name = str(dev["name"])
        low = name.lower()
        is_vbcable = "cable input" in low or "vb-audio" in low
        is_16ch = "16ch" in low
        is_wasapi = "wasapi" in api_name.lower()
        results.append(
            {
                "index": idx,
                "name": name,
                "hostapi": api_name,
                "is_vbcable": is_vbcable,
                "is_16ch": is_16ch,
                "is_wasapi": is_wasapi,
                "label": f"{name} [{api_name}]",
            }
        )

    # Sort: standard VB-CABLE Input + WASAPI first (not 16ch), then other VB-CABLE, then WASAPI
    results.sort(
        key=lambda d: (
            not d["is_vbcable"],
            d["is_16ch"],
            not d["is_wasapi"],
            str(d["name"]).lower(),
        )
    )
    return results


def find_default_vbcable_device() -> Optional[Dict[str, object]]:
    """Auto-detect standard VB-CABLE Input device (prefers 2ch WASAPI over 16ch)."""
    devices = list_output_devices()
    for dev in devices:
        if dev["is_vbcable"]:
            return dev
    return None


class AudioOutputEngine:
    """Manages audio DSP (gain, soft noise gate, mute) and PortAudio output stream."""

    def __init__(
        self,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        target_latency_ms: int = 30,
        on_level: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.jitter = AudioJitterBuffer(sample_rate=sample_rate, target_ms=target_latency_ms)
        self.on_level = on_level

        self.gain: float = 1.0
        self.noise_gate_threshold: float = 0.008
        self.noise_gate_enabled: bool = True
        self.muted: bool = False

        self._stream = None
        self._device_index: Optional[int] = None
        self._running = False
        self._current_rms = 0.0
        self._gate_open_hold = 0

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def current_level(self) -> float:
        return self._current_rms

    def process_block(self, samples: np.ndarray) -> np.ndarray:
        """Apply mute, soft noise gate, gain, and clipping protection."""
        if self.muted or samples.size == 0:
            self._current_rms = 0.0
            return np.zeros_like(samples)

        rms = float(np.sqrt(np.mean(samples * samples)))

        if self.noise_gate_enabled:
            if rms >= self.noise_gate_threshold:
                self._gate_open_hold = 15
            elif self._gate_open_hold > 0:
                self._gate_open_hold -= 1
            else:
                samples = samples * 0.08
                rms *= 0.08

        if self.gain != 1.0:
            samples = np.clip(samples * self.gain, -1.0, 1.0)
            rms = min(1.0, rms * self.gain)

        self._current_rms = min(1.0, rms * 3.0)
        if self.on_level:
            try:
                self.on_level(self._current_rms)
            except Exception:
                pass
        return samples

    def push_audio(self, pcm_bytes: bytes, input_sample_rate: int = DEFAULT_SAMPLE_RATE) -> None:
        self.jitter.push_pcm16(pcm_bytes, input_sample_rate=input_sample_rate)

    def start(self, device_index: Optional[int] = None) -> None:
        if sd is None:
            raise RuntimeError("sounddevice is not installed.")
        self.stop()
        self._device_index = device_index
        self.jitter.clear()

        def _callback(outdata, frames, _time_info, _status):
            block = self.jitter.pop_samples(frames)
            processed = self.process_block(block)
            outdata[:, 0] = processed

        self._stream = sd.OutputStream(
            samplerate=self.sample_rate,
            blocksize=DEFAULT_BLOCKSIZE,
            device=device_index,
            channels=DEFAULT_CHANNELS,
            dtype="float32",
            latency="low",
            callback=_callback,
        )
        self._stream.start()
        self._running = True

    def stop(self) -> None:
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self.jitter.clear()
        self._current_rms = 0.0
