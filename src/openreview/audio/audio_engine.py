"""
OpenReview High-Precision Audio Playback & A/V Sync Engine.
Decodes audio streams directly via PyAV (FFmpeg) into 48kHz Stereo Int16 PCM
in a background thread and streams continuously via QAudioSink for rock-solid
real-time .mov / video playback without QMediaPlayer container lockups.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import wave
from pathlib import Path
from typing import Optional
import numpy as np

from PySide6.QtCore import QObject, Signal, QTimer
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices, QMediaPlayer

from openreview.audio.micro_scrubber import MicroBufferAudioScrubber

logger = logging.getLogger(__name__)


class StreamingPCMAudioBackend(QObject):
    """
    Continuous, non-blocking PyAV -> 48kHz Stereo Int16 PCM -> QAudioSink backend.
    Provides sample-accurate hardware audio clock reporting for audio-mastered A/V sync.
    """

    decode_progress = Signal(int)  # total samples decoded so far
    decode_finished = Signal(bool)

    def __init__(self, sample_rate: int = 48000, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._sample_rate = sample_rate
        self._channels = 2
        self._bytes_per_sample_frame = 4  # 2 channels * 2 bytes (Int16)

        self._lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self._pcm_flat: Optional[np.ndarray] = None
        self._total_samples: int = 0
        self._decode_complete: bool = False
        self._decode_gen: int = 0

        self._is_playing: bool = False
        self._playback_rate: float = 1.0
        self._volume: float = 1.0
        self._is_muted: bool = False
        self._cursor_sample: float = 0.0  # float for fractional shuttle speeds
        self._samples_written_since_start: int = 0
        self._start_cursor_sample: int = 0

        self._sink: Optional[QAudioSink] = None
        self._io = None
        self._init_sink()

        self._feed_timer = QTimer(self)
        self._feed_timer.setInterval(10)  # 10ms low-latency feeder
        self._feed_timer.timeout.connect(self._feed_audio_buffer)

    def _init_sink(self) -> None:
        try:
            device = QMediaDevices.defaultAudioOutput()
            if not device or device.isNull():
                self._sink = None
                self._io = None
                return

            fmt = QAudioFormat()
            fmt.setSampleRate(self._sample_rate)
            fmt.setChannelCount(self._channels)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)

            self._sink = QAudioSink(device, fmt, self)
            # ~60ms hardware buffer for glitch-free real-time streaming + tight latency
            self._sink.setBufferSize(self._sample_rate * self._bytes_per_sample_frame * 60 // 1000)
            self._sink.setVolume(0.0 if self._is_muted else self._volume)
        except Exception as e:
            logger.debug("QAudioSink init failed: %s", e)
            self._sink = None
            self._io = None

    def load_file(self, path: str, scrubber: Optional[MicroBufferAudioScrubber] = None) -> None:
        self.stop()
        with self._lock:
            self._decode_gen += 1
            gen = self._decode_gen
            self._chunks.clear()
            self._pcm_flat = None
            self._total_samples = 0
            self._decode_complete = False
            self._cursor_sample = 0.0

        def _decode_worker():
            # 1. Fast path for 48kHz Int16 WAV
            try:
                with wave.open(path, "rb") as wf:
                    n_ch = wf.getnchannels()
                    sr = wf.getframerate()
                    sw = wf.getsampwidth()
                    n_frames = wf.getnframes()
                    if sw == 2 and sr == self._sample_rate and n_ch in (1, 2) and n_frames > 0:
                        raw = wf.readframes(n_frames)
                        arr = np.frombuffer(raw, dtype=np.int16).reshape(-1, n_ch)
                        if n_ch == 1:
                            arr = np.column_stack([arr[:, 0], arr[:, 0]])
                        arr = np.ascontiguousarray(arr, dtype=np.int16)
                        with self._lock:
                            if gen != self._decode_gen:
                                return
                            self._pcm_flat = arr
                            self._total_samples = len(arr)
                            self._decode_complete = True
                        if scrubber is not None:
                            with scrubber._lock:
                                scrubber._pcm_data = arr
                                scrubber._media_path = path
                                scrubber._is_decoding = False
                        self.decode_finished.emit(True)
                        return
            except Exception:
                pass

            # 2. Incremental PyAV audio-only decode (works for .mov, .mp4, .mkv, .aiff, .flac, etc.)
            container = None
            try:
                import av
                container = av.open(path)
                audio_stream = next((s for s in container.streams if s.type == "audio"), None)
                if not audio_stream:
                    with self._lock:
                        if gen == self._decode_gen:
                            self._decode_complete = True
                    self.decode_finished.emit(False)
                    return

                resampler = av.AudioResampler(format="s16", layout="stereo", rate=self._sample_rate)
                batch: list[np.ndarray] = []
                batch_samples = 0

                for frame in container.decode(audio_stream):
                    with self._lock:
                        if gen != self._decode_gen:
                            return
                    resampled = resampler.resample(frame)
                    if resampled:
                        for r in resampled:
                            arr = np.ascontiguousarray(r.to_ndarray().reshape(-1, 2), dtype=np.int16)
                            batch.append(arr)
                            batch_samples += len(arr)

                    # Flush every ~0.25s of audio so playback starts immediately on long .mov files
                    if batch_samples >= self._sample_rate // 4:
                        merged = np.concatenate(batch, axis=0)
                        with self._lock:
                            if gen != self._decode_gen:
                                return
                            self._chunks.append(merged)
                            self._total_samples += len(merged)
                            self._pcm_flat = None  # invalidate contiguous cache
                        batch.clear()
                        batch_samples = 0

                if batch:
                    merged = np.concatenate(batch, axis=0)
                    with self._lock:
                        if gen != self._decode_gen:
                            return
                        self._chunks.append(merged)
                        self._total_samples += len(merged)

                with self._lock:
                    if gen != self._decode_gen:
                        return
                    if self._chunks:
                        self._pcm_flat = np.ascontiguousarray(np.concatenate(self._chunks, axis=0), dtype=np.int16)
                        self._chunks.clear()
                    self._decode_complete = True
                    full_pcm = self._pcm_flat

                if scrubber is not None and full_pcm is not None:
                    with scrubber._lock:
                        scrubber._pcm_data = full_pcm
                        scrubber._media_path = path
                        scrubber._is_decoding = False
                self.decode_finished.emit(full_pcm is not None and len(full_pcm) > 0)
            except Exception as e:
                logger.debug("StreamingPCMAudioBackend PyAV decode error on %s: %s", path, e)
                with self._lock:
                    if gen == self._decode_gen:
                        self._decode_complete = True
                self.decode_finished.emit(False)
            finally:
                if container is not None:
                    try:
                        container.close()
                    except Exception:
                        pass

        threading.Thread(target=_decode_worker, name="openreview_audio_decode", daemon=True).start()

    def unload(self) -> None:
        self.stop()
        with self._lock:
            self._decode_gen += 1
            self._chunks.clear()
            self._pcm_flat = None
            self._total_samples = 0
            self._decode_complete = False
            self._cursor_sample = 0.0

    def set_volume(self, volume: float) -> None:
        self._volume = max(0.0, min(1.0, float(volume)))
        if self._sink:
            self._sink.setVolume(0.0 if self._is_muted else self._volume)

    def set_muted(self, muted: bool) -> None:
        self._is_muted = bool(muted)
        if self._sink:
            self._sink.setVolume(0.0 if self._is_muted else self._volume)

    def set_playback_rate(self, rate: float) -> None:
        self._playback_rate = max(0.1, min(4.0, float(rate)))

    def playback_rate(self) -> float:
        return self._playback_rate

    def is_playing(self) -> bool:
        return self._is_playing

    def has_pcm(self) -> bool:
        with self._lock:
            return self._total_samples > 0

    def position_ms(self) -> int:
        with self._lock:
            if not self._is_playing:
                return int(round((self._cursor_sample / self._sample_rate) * 1000.0))
            queued_bytes = 0
            if self._sink is not None:
                try:
                    queued_bytes = max(0, self._sink.bufferSize() - self._sink.bytesFree())
                except Exception:
                    queued_bytes = 0
            queued_samples = queued_bytes / self._bytes_per_sample_frame
            played_sample = max(float(self._start_cursor_sample), self._cursor_sample - (queued_samples * self._playback_rate))
            return max(0, int(round((played_sample / self._sample_rate) * 1000.0)))

    def seek_ms(self, target_ms: int) -> None:
        sample_idx = max(0.0, (float(target_ms) / 1000.0) * self._sample_rate)
        with self._lock:
            self._cursor_sample = sample_idx
            self._start_cursor_sample = int(sample_idx)
            self._samples_written_since_start = 0
        if self._is_playing and self._sink is not None:
            try:
                self._sink.reset()
                self._io = self._sink.start()
                self._feed_audio_buffer()
            except Exception:
                pass

    def play(self, start_ms: Optional[int] = None) -> None:
        if start_ms is not None:
            with self._lock:
                self._cursor_sample = max(0.0, (float(start_ms) / 1000.0) * self._sample_rate)
                self._start_cursor_sample = int(self._cursor_sample)
                self._samples_written_since_start = 0

        self._is_playing = True
        if self._sink is not None:
            try:
                if self._sink.state() == QAudio.State.SuspendedState:
                    self._sink.resume()
                else:
                    self._io = self._sink.start()
            except Exception:
                self._io = None
        if not self._feed_timer.isActive():
            self._feed_timer.start()
        self._feed_audio_buffer()

    def pause(self) -> None:
        self._is_playing = False
        self._feed_timer.stop()
        if self._sink is not None:
            try:
                self._sink.suspend()
            except Exception:
                pass

    def stop(self) -> None:
        self._is_playing = False
        self._feed_timer.stop()
        if self._sink is not None:
            try:
                self._sink.stop()
            except Exception:
                pass
        self._io = None

    def _get_pcm_slice_locked(self, start_idx: int, count: int) -> Optional[np.ndarray]:
        if self._total_samples <= 0 or start_idx >= self._total_samples:
            return None
        if self._pcm_flat is None and self._chunks:
            self._pcm_flat = np.ascontiguousarray(np.concatenate(self._chunks, axis=0), dtype=np.int16)
            self._chunks.clear()
        if self._pcm_flat is None:
            return None
        end_idx = min(self._total_samples, start_idx + count)
        if end_idx <= start_idx:
            return None
        return self._pcm_flat[start_idx:end_idx]

    def _feed_audio_buffer(self) -> None:
        if not self._is_playing or self._sink is None or self._io is None:
            return

        try:
            bytes_free = self._sink.bytesFree()
        except Exception:
            return
        if bytes_free < self._bytes_per_sample_frame * 128:
            return

        out_samples = bytes_free // self._bytes_per_sample_frame
        # Cap per-tick write to ~30ms so cursor stays responsive
        max_chunk = (self._sample_rate * 30) // 1000
        out_samples = min(out_samples, max_chunk)
        if out_samples <= 0:
            return

        with self._lock:
            rate = self._playback_rate
            cur = self._cursor_sample
            need_src = int(np.ceil(out_samples * rate)) + 2
            start_i = int(cur)
            src = self._get_pcm_slice_locked(start_i, need_src)
            if src is None or len(src) == 0:
                if self._decode_complete:
                    # End of audio reached: write silence to keep sink clean
                    silence = np.zeros((out_samples, 2), dtype=np.int16)
                    self._io.write(silence.tobytes())
                return

            if abs(rate - 1.0) < 0.005:
                take = min(out_samples, len(src))
                out_arr = src[:take]
                self._cursor_sample = float(start_i + take)
            else:
                avail_src = len(src)
                max_out = int((avail_src - 1) / rate) if avail_src > 1 else 0
                take = min(out_samples, max(0, max_out))
                if take <= 0:
                    return
                idx = np.arange(take, dtype=np.float64) * rate
                i0 = np.floor(idx).astype(np.int64)
                frac = (idx - i0)[:, None]
                i1 = np.minimum(i0 + 1, avail_src - 1)
                interp = src[i0].astype(np.float64) * (1.0 - frac) + src[i1].astype(np.float64) * frac
                out_arr = np.clip(interp, -32768, 32767).astype(np.int16)
                self._cursor_sample = cur + (take * rate)

            self._samples_written_since_start += len(out_arr)

        try:
            self._io.write(np.ascontiguousarray(out_arr, dtype=np.int16).tobytes())
        except Exception:
            pass


class AudioEngine(QObject):
    """
    Studio-grade Audio Playback Engine for OpenReview.
    Synchronizes audio output to video/sequence playback with sub-frame accuracy.
    """

    volume_changed = Signal(float)  # 0.0 to 1.0
    mute_changed = Signal(bool)
    offsets_changed = Signal(float, int)  # (offset_sec, offset_frames)
    scrubbing_changed = Signal(bool)
    track_loaded = Signal(str)
    track_unloaded = Signal()

    SUPPORTED_AUDIO_EXTENSIONS = {
        ".wav", ".mp3", ".aac", ".flac", ".ogg", ".aiff", ".m4a",
        ".mov", ".mp4", ".mkv", ".avi", ".webm", ".wmv", ".flv", ".m4v", ".mpg", ".mpeg", ".ts", ".m2ts",
    }

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._media_path: Optional[str] = None
        self._volume: float = 1.0
        self._is_muted: bool = False
        self._scrubbing_enabled: bool = True
        self._offset_seconds: float = 0.0
        self._offset_frames: int = 0
        self._fps: float = 24.0
        self._start_frame: int = 1001
        self._last_synced_frame: Optional[int] = None

        # Optional test-stub compatibility (_player injected by unit tests)
        self._player = None

        # Primary PyAV + QAudioSink streaming backend (replaces QMediaPlayer for .mov/video)
        self._stream_backend = StreamingPCMAudioBackend(sample_rate=48000, parent=self)
        self._stream_backend.set_volume(self._volume)
        self._stream_backend.set_muted(self._is_muted)

        # Ultra-low latency micro-buffer audio scrubbing engine
        self._micro_scrubber = MicroBufferAudioScrubber(sample_rate=48000, parent=self)
        self._micro_scrubber.set_volume(self._volume)
        self._micro_scrubber.set_muted(self._is_muted)

        # Scrubbing burst timer (fallback)
        self._scrub_timer = QTimer(self)
        self._scrub_timer.setSingleShot(True)
        self._scrub_timer.timeout.connect(self._stop_scrub_burst)
        self._last_scrub_timestamp: float = 0.0
        self._last_player_burst: float = 0.0

    # --------------------------------------------------------------------------
    # Track Loading & Verification
    # --------------------------------------------------------------------------
    def is_supported_file(self, file_path: str | Path) -> bool:
        ext = Path(file_path).suffix.lower()
        return ext in self.SUPPORTED_AUDIO_EXTENSIONS

    def load_audio(self, file_path: str | Path) -> bool:
        """Load an audio or video file with audio track into the streaming PCM engine."""
        p = Path(file_path)
        if not p.is_file():
            return False

        self._scrub_timer.stop()
        self._last_synced_frame = None
        self._media_path = str(p.resolve())
        if self._player is not None:
            self._player.stop()
        self._stream_backend.load_file(self._media_path, scrubber=self._micro_scrubber)
        self.track_loaded.emit(self._media_path)
        return True

    def unload_audio(self) -> None:
        """Unload active audio file."""
        self._scrub_timer.stop()
        self._last_synced_frame = None
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl()) if False else None
        self._stream_backend.unload()
        if self._micro_scrubber:
            self._micro_scrubber.unload()
        self._media_path = None
        self.track_unloaded.emit()

    def has_audio(self) -> bool:
        """True if an audio file or video with audio track is loaded."""
        return self._media_path is not None

    @property
    def media_path(self) -> Optional[str]:
        return self._media_path

    @property
    def current_file(self) -> Optional[str]:
        """Convenience alias for media_path."""
        return self._media_path

    # --------------------------------------------------------------------------
    # Volume & Mute Controls
    # --------------------------------------------------------------------------
    def get_volume(self) -> float:
        return self._volume

    def set_volume(self, volume: float) -> None:
        """Set volume (0.0 to 1.0)."""
        self._volume = max(0.0, min(1.0, float(volume)))
        self._stream_backend.set_volume(self._volume)
        if hasattr(self, "_micro_scrubber") and self._micro_scrubber:
            self._micro_scrubber.set_volume(self._volume)
        self.volume_changed.emit(self._volume)

    def is_muted(self) -> bool:
        return self._is_muted

    def set_muted(self, muted: bool) -> None:
        """Set mute state."""
        self._is_muted = bool(muted)
        self._stream_backend.set_muted(self._is_muted)
        if hasattr(self, "_micro_scrubber") and self._micro_scrubber:
            self._micro_scrubber.set_muted(self._is_muted)
        self.mute_changed.emit(self._is_muted)

    def toggle_mute(self) -> bool:
        """Toggle mute state. Returns new mute state."""
        self.set_muted(not self._is_muted)
        return self._is_muted

    @property
    def is_playing(self) -> bool:
        """Return True if audio engine is currently playing."""
        if self._player is not None:
            return self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        return self._stream_backend.is_playing()

    # --------------------------------------------------------------------------
    # Scrubbing Controls
    # --------------------------------------------------------------------------
    def is_scrubbing_enabled(self) -> bool:
        return self._scrubbing_enabled

    def set_scrubbing_enabled(self, enabled: bool) -> None:
        self._scrubbing_enabled = bool(enabled)
        if not self._scrubbing_enabled:
            self._scrub_timer.stop()
        self.scrubbing_changed.emit(self._scrubbing_enabled)

    # --------------------------------------------------------------------------
    # Audio Offset Management
    # --------------------------------------------------------------------------
    def get_offset_seconds(self) -> float:
        return self._offset_seconds

    def set_offset_seconds(self, seconds: float) -> None:
        """Set track offset in fractional seconds."""
        self._offset_seconds = float(seconds)
        self.offsets_changed.emit(self._offset_seconds, self._offset_frames)

    def get_offset_frames(self) -> int:
        return self._offset_frames

    def set_offset_frames(self, frames: int) -> None:
        """Set track offset in whole frames."""
        self._offset_frames = int(frames)
        self.offsets_changed.emit(self._offset_seconds, self._offset_frames)

    def reset_offsets(self) -> None:
        """Reset all seconds and frame offsets back to zero."""
        self._offset_seconds = 0.0
        self._offset_frames = 0
        self.offsets_changed.emit(0.0, 0)

    # --------------------------------------------------------------------------
    # Time & Position Calculation & Master Clock
    # --------------------------------------------------------------------------
    def set_sequence_context(self, start_frame: int, fps: float) -> None:
        """Set project sequence context for frame-to-time conversion."""
        self._start_frame = start_frame
        self._fps = max(1.0, float(fps))

    def frame_to_ms(self, frame: int) -> int:
        """
        Calculate audio timestamp in milliseconds for given frame.
        Includes configured seconds and frame offsets.
        """
        fps = self._fps if self._fps > 0 else 24.0
        frame_delta = frame - self._start_frame
        base_sec = frame_delta / fps
        total_offset_sec = self._offset_seconds + (self._offset_frames / fps)
        target_sec = base_sec + total_offset_sec
        return max(0, int(round(target_sec * 1000.0)))

    def get_master_clock_ms(self) -> Optional[int]:
        """
        Return the hardware audio clock position in timeline-relative milliseconds
        when audio is actively playing (for audio-mastered A/V sync).
        Returns None if muted, paused, or no PCM stream is active.
        """
        if self._is_muted or not self.has_audio() or not self._stream_backend.is_playing():
            return None
        if not self._stream_backend.has_pcm():
            return None
        raw_ms = self._stream_backend.position_ms()
        fps = self._fps if self._fps > 0 else 24.0
        total_offset_ms = (self._offset_seconds + (self._offset_frames / fps)) * 1000.0
        return max(0, int(round(raw_ms - total_offset_ms)))

    # --------------------------------------------------------------------------
    # Playback Synchronization
    # --------------------------------------------------------------------------
    def pause(self, frame: Optional[int] = None) -> None:
        """Immediately pause audio playback and cancel any active scrub burst."""
        self._scrub_timer.stop()
        if hasattr(self, "_micro_scrubber") and self._micro_scrubber:
            self._micro_scrubber.stop()
        if not self.has_audio():
            return

        if self._player is not None:
            if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self._player.pause()
            if frame is not None:
                target_ms = self.frame_to_ms(frame)
                self._player.setPosition(target_ms)
                self._last_synced_frame = frame
            return

        self._stream_backend.pause()
        if frame is not None:
            target_ms = self.frame_to_ms(frame)
            self._stream_backend.seek_ms(target_ms)
            self._last_synced_frame = frame

    def sync_to_ms(self, target_ms: int, is_playing: bool, shuttle_speed: float = 1.0, frame: Optional[int] = None) -> None:
        """Synchronize audio playback directly to target timestamp in milliseconds."""
        if not self.has_audio():
            return

        # Test-stub path when _player is explicitly injected
        if self._player is not None:
            if is_playing and 0.1 <= shuttle_speed <= 2.0:
                self._scrub_timer.stop()
                if abs(self._player.playbackRate() - shuttle_speed) > 0.01:
                    self._player.setPlaybackRate(float(shuttle_speed))
                was_playing = self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
                is_discontinuous = (
                    self._last_synced_frame is None
                    or (frame is not None and self._last_synced_frame is not None and (frame < self._last_synced_frame or (frame - self._last_synced_frame) > 2))
                )
                current_pos = self._player.position()
                if not was_playing or is_discontinuous or abs(current_pos - target_ms) > 85:
                    self._player.setPosition(target_ms)
                if not was_playing:
                    self._player.play()
                if frame is not None:
                    self._last_synced_frame = frame
            else:
                self._scrub_timer.stop()
                if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                    self._player.pause()
                self._player.setPosition(target_ms)
                if frame is not None:
                    self._last_synced_frame = frame
            return

        # Native PyAV + QAudioSink streaming path
        if is_playing and 0.1 <= shuttle_speed <= 2.0:
            self._scrub_timer.stop()
            if hasattr(self, "_micro_scrubber") and self._micro_scrubber:
                self._micro_scrubber.stop()
            if abs(self._stream_backend.playback_rate() - shuttle_speed) > 0.01:
                self._stream_backend.set_playback_rate(float(shuttle_speed))

            was_playing = self._stream_backend.is_playing()
            is_discontinuous = (
                self._last_synced_frame is None
                or (frame is not None and self._last_synced_frame is not None and (frame < self._last_synced_frame or (frame - self._last_synced_frame) > 2))
            )
            current_pos = self._stream_backend.position_ms()
            if not was_playing:
                self._stream_backend.play(start_ms=target_ms)
            elif is_discontinuous or abs(current_pos - target_ms) > 60:
                self._stream_backend.seek_ms(target_ms)
            if frame is not None:
                self._last_synced_frame = frame
        else:
            self._scrub_timer.stop()
            self._stream_backend.pause()
            self._stream_backend.seek_ms(target_ms)
            if frame is not None:
                self._last_synced_frame = frame

    def sync_to_frame(self, frame: int, is_playing: bool, shuttle_speed: float = 1.0) -> None:
        """
        Synchronize audio playback with video clock state.
        If playing forward between 0.1x and 2.0x speed, plays audio at scaled rate.
        If paused, stopped, in reverse, or shuttling at > 2.0x speed, immediately pauses audio.
        """
        target_ms = self.frame_to_ms(frame)
        self.sync_to_ms(target_ms, is_playing, shuttle_speed, frame=frame)

    def scrub_to_ms(self, target_ms: int, frame: int, fps: Optional[float] = None) -> None:
        """Scrub audio directly to target timestamp in milliseconds."""
        if not self.has_audio() or not self._scrubbing_enabled or self._is_muted:
            return

        now = time.perf_counter()
        if (now - self._last_scrub_timestamp) < 0.025:  # 25ms throttle (~40Hz max audio bursts)
            return
        self._last_scrub_timestamp = now

        self._last_synced_frame = frame
        rate_fps = fps or self._fps

        if hasattr(self, "_micro_scrubber") and self._micro_scrubber and self._micro_scrubber.has_pcm():
            self._scrub_timer.stop()
            self._stream_backend.pause()
            try:
                if self._micro_scrubber.scrub(target_ms, frame, rate_fps):
                    return
            except Exception as e:
                logger.debug("MicroBufferAudioScrubber scrub failed: %s", e)

        if self._player is not None:
            self._player.setPosition(target_ms)
            if (now - getattr(self, "_last_player_burst", 0.0)) > 0.08:
                self._last_player_burst = now
                if abs(self._player.playbackRate() - 1.0) > 0.01:
                    self._player.setPlaybackRate(1.0)
                self._player.play()
                self._scrub_timer.start(60)

    def scrub_frame(self, frame: int) -> None:
        """Scrub audio at given frame using low-latency micro-buffer engine."""
        target_ms = self.frame_to_ms(frame)
        self.scrub_to_ms(target_ms, frame, self._fps)

    def _stop_scrub_burst(self) -> None:
        if self._player is not None and self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        self._stream_backend.pause()
