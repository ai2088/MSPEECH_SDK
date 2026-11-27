#!/usr/bin/env python3
# -*- encoding: utf-8 -*-
"""Capture library on-device self-test: mspeech-capture three capture sources (mic/loopback/mix) → PCM written to WAV.

Usage:
  python tests/selftest_capture_flow.py [--source mic|loopback|mix]
       [--seconds 10] [--expect-tone-hz 440] [--device-mic-fallback]
       [--ready-timeout 30] [--sdk-dir PATH]

Prerequisites: the mspeech_sdk artifact contains `libmspeech_capture.*`. loopback/mix require macOS 13+ and
Screen Recording permission (mix also requires Microphone permission); when unauthorized, start is rejected with -33 — the script classifies output by failure
reason and does not fake a pass. `--device-mic-fallback` (off by default): when mic start fails with -30
(no input device / stream creation failure), fall back to the ready device microphone (dm.start_record +
1002 event) and continue capture.

Steps:
  1. `check_permissions` prints Microphone/Screen Recording status;
  2. create + start (source from the argument); loopback/mix automatically play a sound 1s after starting:
     Windows generates a temporary 440Hz (or --expect-tone-hz) WAV and plays it via winsound;
     macOS plays a system sound (afplay + AIFF);
  3. Collect --seconds seconds of PCM frames (count/duration/window RMS/peak, optional dominant frequency);
  4. stop + destroy, write `tests/logs/capture_selftest_<ts>_<source>.wav` (16k/mono/16bit;
     fallback path filename suffix `_mic_device`).

Gates: start rc==0; frame count ≥ seconds*50*0.8; loopback/mix additionally require recorded window RMS >
threshold and peak > 2000 (thresholds see the constant comments below, adjustable per actual probe volume); when
`--expect-tone-hz` is given, the measured dominant frequency must also differ from the expected value by ≤ 8.8Hz (when a 44.1kHz endpoint is wrongly resampled as
48kHz, 440Hz becomes about 479Hz); mic only requires frame count (energy is display-only); WAV written to disk
is non-empty; cleanup calls raise no binding exceptions. Exit code: 0 if all gates pass; otherwise 1 (Ctrl+C 130)."""
from __future__ import annotations

import argparse
import ctypes as c
import math
import os
import pathlib
import queue
import subprocess
import sys
import tempfile
import time
import wave
from array import array

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from constants import EVENT_PCM_DATA, VOICE_SEEK_READY_SECONDS, console_marks
from sdk_loader import (
    CaptureLib,
    DeviceManagerLib,
    DmConfig,
    has_ble_library,
    locate_sdk_dir,
)
from selftest_voice_flow import cleanup, wait_ready_device

PASS, FAIL = console_marks()

FRAMES_PER_SECOND = 50       # Each frame is 20ms (320 samples × 2 bytes = 640 bytes)
FRAME_COUNT_RATIO = 0.8      # Frame count gate ratio: seconds * 50 * 0.8
WINDOW_FRAMES = 50           # Energy window: 50 frames ≈ 1s (aligned with Demo energy instrumentation semantics)
# loopback/mix energy gate: window RMS and peak must both pass (Ping's actual volume varies with system volume,
# if it fails on a real device, first raise the system volume, then lower this threshold as needed — mic, which only records and is not gated, is unaffected).
LOOPBACK_WINDOW_RMS_THRESHOLD = 300
LOOPBACK_PEAK_THRESHOLD = 2000
SOUND_PLAY_DELAY_SECONDS = 1.0  # Play sound 1s after start (loopback/mix)
SOUND_CANDIDATES = (
    "/System/Library/Sounds/Ping.aiff",
    "/System/Library/Sounds/Glass.aiff",
)
TONE_TOLERANCE_HZ = 8.8           # --expect-tone-hz gate tolerance (about ±2%)
TONE_WINDOW_SECONDS = 0.5         # Dominant frequency analysis uses the 0.5s window with the highest energy
WINDOWS_PROBE_SECONDS = 1.5       # Windows probe tone duration
WINDOWS_PROBE_SAMPLE_RATE = 44100
WINDOWS_PROBE_PREFIX = "mspeech_probe_"
SELFTEST_KEEP = 5            # Number of capture_selftest_* WAV files to keep
PCM_SAMPLE_RATE = 16000      # Library output sample rate (WAV header)

ERROR_CLASSES = {
    -13: "PARAM（参数/请求非法）",
    -21: "NOT_STARTED（未在采集）",
    -25: "BUFFER（输出缓冲不足）",
    -26: "PLATFORM（平台不支持 / 回环需 macOS 13+）",
    -28: "BUSY（采集会话被占用）",
    -30: "SYSTEM（无输入设备/建流失败）",
    -33: "PERMISSION（麦克风/屏幕录制权限缺失）",
    -99: "UNKNOWN（绑定层异常/未知错误）",
}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="UIdemo 采集库真机自测（mspeech-capture）")
    parser.add_argument("--source", metavar="mic|loopback|mix", default="mic",
                        help="采集源：mic 麦克风（默认）/ loopback 系统声音 / mix 混音")
    parser.add_argument("--seconds", type=float, default=10.0,
                        help="采集时长秒（默认 10）")
    parser.add_argument("--expect-tone-hz", type=float, default=None, metavar="HZ",
                        help="要求测得主频与期望值相差 ≤ 8.8Hz（loopback/mix；可选）")
    parser.add_argument("--device-mic-fallback", action="store_true",
                        help="mic 无输入设备（start -30）时回退已就绪设备麦克风")
    parser.add_argument("--ready-timeout", type=float,
                        default=float(VOICE_SEEK_READY_SECONDS),
                        help=f"回退路径等待设备就绪上限秒（默认 {VOICE_SEEK_READY_SECONDS}）")
    parser.add_argument("--sdk-dir", type=pathlib.Path, default=None,
                        help="SDK 动态库目录（默认自动定位 sdk）")
    return parser.parse_args(argv)


def validate_args(args) -> str | None:
    """Argument validity; returns the reason when invalid (main exits 1 with [FAIL])."""
    if args.seconds <= 0:
        return f"非法 --seconds={args.seconds:g}（需 > 0）"
    if args.expect_tone_hz is not None and args.expect_tone_hz <= 0:
        return f"非法 --expect-tone-hz={args.expect_tone_hz:g}（需 > 0）"
    if args.source not in ("mic", "loopback", "mix"):
        return f"非法 --source {args.source!r}；可选: mic, loopback, mix"
    return None


def classify(rc) -> str:
    """Error code → failure reason classification (unknown codes are output as-is)."""
    return ERROR_CLASSES.get(rc, f"rc={rc}")


def capture_wav_name(source, stamp=None) -> str:
    """Self-test WAV filename: `capture_selftest_<ts>_<source>.wav` (timestamp is injectable for testing)."""
    moment = time.time() if stamp is None else stamp
    return (f"capture_selftest_{time.strftime('%Y%m%d_%H%M%S', time.localtime(moment))}"
            f"_{int(moment * 1000) % 1000:03d}_{source}.wav")


def capture_energy_ok(source, window_rms_max, peak) -> bool:
    """Energy gate: mic checks frame count only (always True); loopback/mix require both window RMS/peak to pass."""
    if source in ("loopback", "mix"):
        return (window_rms_max > LOOPBACK_WINDOW_RMS_THRESHOLD
                and peak > LOOPBACK_PEAK_THRESHOLD)
    return True


def capture_fallback_allowed(source, rc, enabled) -> bool:
    """Allow falling back to the device microphone when mic start fails (-30 no input device / stream creation failure) and this is explicitly enabled."""
    return bool(enabled) and source == "mic" and rc == -30


def capture_permission_guidance(source) -> str:
    """start -33 → permission guidance text (gives the corresponding system settings path per capture source)."""
    if source == "loopback":
        return "请在 系统设置→隐私与安全性→屏幕录制 授权后重试"
    if source == "mix":
        return "请在 系统设置→隐私与安全性→屏幕录制与麦克风 均授权后重试"
    return "请在 系统设置→隐私与安全性→麦克风 授权后重试"


def pcm_sample_stats(raw: bytes):
    """A chunk of 16bit LE PCM → `(sample count, sum of squares, absolute peak)` (trailing odd byte is ignored)."""
    samples = array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    ss = 0
    peak = 0
    for sample in samples:
        ss += sample * sample
        magnitude = -sample if sample < 0 else sample
        if magnitude > peak:
            peak = magnitude
    return len(samples), ss, peak


def pcm_rms(ss: int, n: int) -> int:
    """Energy root mean square (rounded); 0 when there are no samples."""
    if n <= 0:
        return 0
    return int((ss / n) ** 0.5)


def write_tone_wav(path: pathlib.Path, frequency_hz: float,
                   seconds: float = WINDOWS_PROBE_SECONDS,
                   sample_rate: int = WINDOWS_PROBE_SAMPLE_RATE) -> None:
    """Write a 16bit mono sine wave WAV (Windows probe tone; standard library only)."""
    amplitude = 0.25 * 32767
    samples = array("h", (
        int(amplitude * math.sin(2.0 * math.pi * frequency_hz * index / sample_rate))
        for index in range(int(seconds * sample_rate))
    ))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(samples.tobytes())


def tone_frequency_hz(raw: bytes, sample_rate: int = PCM_SAMPLE_RATE,
                      expected_hz: float = 440.0) -> float | None:
    """Estimate the dominant frequency of the loudest window in 16bit LE mono PCM (Goertzel, 1Hz resolution).

    Scans only within ±25% of expected_hz; pure function, no I/O. When samples are insufficient or the window is entirely silent,
    returns None.
    """
    samples = array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    window_size = int(sample_rate * TONE_WINDOW_SECONDS)
    if len(samples) < window_size:
        return None
    best_start, best_energy = 0, -1
    for start in range(0, len(samples) - window_size + 1, window_size // 2):
        energy = sum(sample * sample for sample in samples[start:start + window_size])
        if energy > best_energy:
            best_start, best_energy = start, energy
    if best_energy <= 0:
        return None
    window = samples[best_start:best_start + window_size]
    low = max(1, int(expected_hz * 0.75))
    high = int(expected_hz * 1.25)
    best_hz, best_power = None, -1.0
    for hz in range(low, high + 1):
        coeff = 2.0 * math.cos(2.0 * math.pi * hz / sample_rate)
        s_prev = s_prev2 = 0.0
        for sample in window:
            current = sample + coeff * s_prev - s_prev2
            s_prev2, s_prev = s_prev, current
        power = s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2
        if power > best_power:
            best_hz, best_power = float(hz), power
    return best_hz


def finalize_frames(frames, source, out_dir, stats) -> None:
    """Frame list → statistics (frame count/window RMS/peak) + WAV written to disk (written back into stats)."""
    stats["frames"] = len(frames)
    stats["bytes"] = sum(len(frame) for frame in frames)
    total_n = 0
    total_ss = 0
    peak = 0
    window_rms_max = 0
    window_ss = 0
    window_n = 0
    for index, frame in enumerate(frames):
        n, ss, frame_peak = pcm_sample_stats(frame)
        total_n += n
        total_ss += ss
        peak = max(peak, frame_peak)
        window_ss += ss
        window_n += n
        if (index + 1) % WINDOW_FRAMES == 0 or index == len(frames) - 1:
            window_rms_max = max(window_rms_max, pcm_rms(window_ss, window_n))
            window_ss = 0
            window_n = 0
    stats["rms"] = pcm_rms(total_ss, total_n)
    stats["peak"] = peak
    stats["window_rms_max"] = window_rms_max
    expected_tone = stats.get("expect_tone_hz")
    if expected_tone:
        raw = b"".join(frames)
        raw = raw[: len(raw) - (len(raw) % 2)]
        stats["tone_hz"] = tone_frequency_hz(raw, PCM_SAMPLE_RATE, expected_tone)
    path, error = write_wav(frames, source, out_dir)
    stats["wav_path"] = str(path) if path is not None else None
    stats["wav_error"] = error


def write_wav(frames, source, out_dir: pathlib.Path):
    """16k/mono/16bit PCM frames → `capture_selftest_<ts>_<source>.wav`; returns (path, error)."""
    payload = b"".join(frames)
    payload = payload[: len(payload) - (len(payload) % 2)]
    path = out_dir / capture_wav_name(source)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(PCM_SAMPLE_RATE)
            wav.writeframes(payload)
    except (OSError, wave.Error) as exc:
        return path, str(exc)
    prune_selftest_wavs(out_dir)
    return path, None


def prune_selftest_wavs(directory: pathlib.Path, keep: int = SELFTEST_KEEP) -> None:
    """Keep the most recent keep `capture_selftest_*.wav` files (delete oldest by mtime); failures are silent."""
    try:
        files = sorted(directory.glob("capture_selftest_*.wav"),
                       key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for stale in (files[:-keep] if keep > 0 else files):
        try:
            stale.unlink()
        except OSError:
            pass


def play_probe_sound(expected_tone_hz: float | None = None,
                     seconds: float = WINDOWS_PROBE_SECONDS) -> str:
    """Play sound for loopback/mix self-test: temporary probe WAV on Windows; system sound on macOS."""
    if sys.platform == "win32":
        return play_windows_probe(expected_tone_hz or 440.0, seconds)
    return play_macos_probe()


def play_windows_probe(frequency_hz: float,
                       seconds: float = WINDOWS_PROBE_SECONDS) -> str:
    """Windows probe: generate a temporary WAV and play it asynchronously; returns the path for cleanup (empty string on failure).

    WASAPI loopback produces no frames when no audio is playing, so the probe must cover the entire capture window.
    """
    import winsound

    path = pathlib.Path(tempfile.gettempdir()) / (
        f"{WINDOWS_PROBE_PREFIX}{os.getpid()}.wav")
    try:
        write_tone_wav(path, frequency_hz, max(seconds, WINDOWS_PROBE_SECONDS))
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
    except (OSError, RuntimeError) as exc:
        print(f"[warn] winsound 播放失败: {exc}")
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return ""
    return str(path)


def cleanup_probe_sound(path) -> None:
    """Stop probe playback and delete the Windows temporary WAV (macOS system sounds are not deleted)."""
    if not path or sys.platform != "win32":
        return
    try:
        import winsound
        winsound.PlaySound(None, winsound.SND_PURGE)
    except (OSError, RuntimeError):
        pass
    try:
        pathlib.Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def play_macos_probe() -> str:
    """Play sound for macOS loopback/mix self-test: falls back to Glass when the Ping file is missing; returns the played file (empty string on failure)."""
    path = next((item for item in SOUND_CANDIDATES if pathlib.Path(item).is_file()), None)
    if path is None:
        print(f"[warn] 系统音效缺失（已尝试: {', '.join(SOUND_CANDIDATES)}）")
        return ""
    proc = None
    stderr = ""
    try:
        # Independent session (start_new_session): host Ctrl+C does not interrupt playback; child process is reclaimed on timeout/exception.
        proc = subprocess.Popen(["afplay", path], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True,
                                start_new_session=True)
        _stdout, stderr = proc.communicate(timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"[warn] afplay 调用失败: {exc}")
        return ""
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()
    if proc.returncode != 0:
        print(f"[warn] afplay rc={proc.returncode}: {stderr.strip()}")
        return ""
    return path


def capture_gates(stats) -> list:
    """Gate checks → `[(name, passed, detail)]` (aligned with the meeting/ocr self-test style)."""
    expected = int(stats["seconds"] * FRAMES_PER_SECOND * FRAME_COUNT_RATIO)
    start_rc = stats.get("start_rc")
    start_ok = start_rc == 0 or bool(stats.get("fallback"))
    start_detail = f"rc={start_rc}"
    if stats.get("fallback"):
        start_detail += "（已回退设备麦克风）"
    if start_rc == -33:
        start_detail += (f"（权限不足：{capture_permission_guidance(stats['source'])}）")
    elif start_rc not in (None, 0):
        start_detail += f"（{classify(start_rc)}）"

    frames_ok = stats.get("frames", 0) >= expected
    energy_ok = capture_energy_ok(stats["source"], stats.get("window_rms_max", 0),
                                  stats.get("peak", 0))
    energy_detail = (f"window_rms={stats.get('window_rms_max', 0)} "
                     f"peak={stats.get('peak', 0)} "
                     f"rms={stats.get('rms', 0)}")
    if stats["source"] not in ("loopback", "mix"):
        energy_name = "mic 能量（仅展示，不作门槛）"
    else:
        energy_name = (f"能量窗口 RMS>{LOOPBACK_WINDOW_RMS_THRESHOLD} 且 "
                       f"峰值>{LOOPBACK_PEAK_THRESHOLD}")
    wav_path = pathlib.Path(stats["wav_path"] or "")
    wav_ok = (stats.get("wav_error") is None and stats.get("wav_path")
              and wav_path.is_file() and wav_path.stat().st_size > 44)
    wav_detail = (f"{stats.get('wav_path')}（{stats.get('bytes', 0)} 字节）"
                  if wav_ok else f"落盘失败: {stats.get('wav_error') or '无数据'}")
    cleanup_problems = list(stats.get("cleanup_errors") or [])
    for name in ("stop_rc", "destroy_rc"):
        rc = stats.get(name)
        if rc not in (None, 0):
            cleanup_problems.append(f"{name}={rc}")
    gates = [
        ("capture start rc==0", start_ok, start_detail),
        (f"帧数 ≥ {expected}", frames_ok, f"{stats.get('frames', 0)} 帧"),
        (energy_name, energy_ok, energy_detail),
        ("WAV 落盘非空", wav_ok, wav_detail),
        ("清理调用 rc==0 且无绑定异常", not cleanup_problems,
         f"{len(cleanup_problems)} 条"
         + (f"：{cleanup_problems[:3]}" if cleanup_problems else "")),
    ]
    expected_tone = stats.get("expect_tone_hz")
    if expected_tone:
        measured = stats.get("tone_hz")
        tone_ok = (measured is not None
                   and abs(measured - expected_tone) <= TONE_TOLERANCE_HZ)
        gates.append((
            f"主频 ≈ {expected_tone:g}Hz（±{TONE_TOLERANCE_HZ:g}）",
            tone_ok,
            f"measured={measured if measured is not None else 'N/A'}Hz",
        ))
    return gates


def run_capture(capture, args, stats, out_dir) -> None:
    """CaptureLib main path: create → start → collect frames → stop/destroy → WAV."""
    audio_frames: queue.Queue = queue.Queue()
    events: queue.Queue = queue.Queue()

    def on_audio(data, size, _user):
        audio_frames.put(c.string_at(data, size) if data and size else b"")

    def on_event(raw, _user):
        events.put(raw.decode("utf-8", "replace") if raw else "{}")

    handle = None
    try:
        try:
            handle = capture.create(on_audio, on_event)
        except Exception as exc:  # noqa: BLE001 record binding-layer exceptions as failures as-is
            stats["start_rc"] = None
            stats["start_error"] = f"create 异常: {exc}"
            print(f"  [capture] create 异常: {exc}")
            return
        try:
            rc = capture.start(handle, {"source": args.source})
        except Exception as exc:  # noqa: BLE001
            stats["start_rc"] = None
            stats["start_error"] = f"start 异常: {exc}"
            print(f"  [capture] start 异常: {exc}")
            return
        stats["start_rc"] = rc
        stats["start_error"] = capture.last_error() if rc != 0 else ""
        print(f"  [capture] start source={args.source} rc={rc}")
        if rc != 0:
            print(f"  [capture] {classify(rc)}: {stats['start_error']}")
            return

        frames = []
        started = time.monotonic()
        deadline = started + args.seconds
        played = False
        while time.monotonic() < deadline:
            if (args.source in ("loopback", "mix") and not played
                    and time.monotonic() - started >= SOUND_PLAY_DELAY_SECONDS):
                played = True
                probe = play_probe_sound(args.expect_tone_hz, args.seconds)
                if probe:
                    stats["probe"] = probe
                    print(f"  [probe] 已播放 {probe}")
            try:
                frames.append(audio_frames.get(timeout=0.1))
            except queue.Empty:
                continue
        try:
            stats["stop_rc"] = capture.stop(handle)
        except Exception as exc:  # noqa: BLE001
            stats["cleanup_errors"].append(f"capture stop: {exc}")
        # After stop returns normally there are no new callbacks; drain already-delivered frames from the queue before destroying the handle.
        while True:
            try:
                frames.append(audio_frames.get_nowait())
            except queue.Empty:
                break
        try:
            stats["destroy_rc"] = capture.destroy(handle)
        except Exception as exc:  # noqa: BLE001
            stats["cleanup_errors"].append(f"capture destroy: {exc}")
        handle = None
        print(f"  [capture] stop rc={stats.get('stop_rc')} "
              f"destroy rc={stats.get('destroy_rc')}；"
              f"PCM {len(frames)} 帧 / {sum(len(f) for f in frames)} 字节")
        finalize_frames(frames, stats["wav_source"], out_dir, stats)
    finally:
        if handle is not None:
            for name in ("stop", "destroy"):
                try:
                    getattr(capture, name)(handle)
                except Exception:  # noqa: BLE001
                    pass
        # Probe playback must be stopped and temporary files cleaned up on the exception / stop / Ctrl+C paths.
        cleanup_probe_sound(stats.get("probe"))
        while True:
            try:
                event = events.get_nowait()
            except queue.Empty:
                break
            stats["events"].append(event)
            if event and "\"error\"" in event:
                print(f"  [capture] event: {event}")


def run_device_mic_fallback(sdk_dir, args, stats, out_dir) -> None:
    """Fall back to the device microphone (dm.start_record + 1002 event) to continue the self-test when mic has no input device."""
    stats["fallback"] = True
    stats["wav_source"] = "mic_device"
    dm = None
    dm_handle = None
    record_active = False
    addr = None
    dm_events: queue.Queue = queue.Queue()

    def on_dm_event(code, data, size, event_addr, _user):
        event_addr_s = event_addr.decode("utf-8", "replace") if event_addr else ""
        raw = c.string_at(data, size) if data and size else b""
        dm_events.put((code, event_addr_s, raw))

    try:
        dm = DeviceManagerLib(sdk_dir)
        ble = has_ble_library(sdk_dir)
        config = DmConfig(device_names=None, paired_only=1, enable_usb=1,
                          enable_ble=1 if ble else 0, usb_scan_interval_ms=0, flags=1)
        dm_handle = dm.create(config, on_dm_event)
        rc = dm.start(dm_handle)
        if rc != 0:
            stats["cleanup_errors"].append(
                f"fallback dm.start rc={rc}: {dm.last_error()}")
            return
        addr = wait_ready_device(dm, dm_handle, dm_events, args.ready_timeout)
        stats["device"] = addr
        if addr is None:
            stats["cleanup_errors"].append("fallback 无就绪设备（设备麦克风不可用）")
            return
        rc = dm.start_record(dm_handle, addr)
        if rc != 0:
            stats["cleanup_errors"].append(
                f"fallback start_record rc={rc}: {dm.last_error()}")
            return
        record_active = True
        frames = []
        deadline = time.monotonic() + args.seconds
        while time.monotonic() < deadline:
            _pump_dm_frames(dm_events, addr, frames)
            time.sleep(0.005)
        try:
            stats["stop_record_rc"] = dm.stop_record(dm_handle, addr)
        except Exception as exc:  # noqa: BLE001
            stats["cleanup_errors"].append(f"fallback stop_record: {exc}")
        record_active = False
        _pump_dm_frames(dm_events, addr, frames)  # Late frames already delivered before teardown
        print(f"  [fallback] 设备 {addr} 采集 {len(frames)} 帧")
        finalize_frames(frames, stats["wav_source"], out_dir, stats)
    except Exception as exc:  # noqa: BLE001
        stats["cleanup_errors"].append(f"fallback 异常: {exc}")
    finally:
        if record_active and dm is not None and dm_handle is not None and addr:
            try:
                dm.stop_record(dm_handle, addr)
            except Exception:  # noqa: BLE001
                pass
        cleanup(dm, dm_handle)
        while True:
            try:
                dm_events.get_nowait()
            except queue.Empty:
                break


def _pump_dm_frames(dm_events, addr, frames) -> None:
    """Consume dm events: enqueue 1002 PCM frames from the target device (all other events are discarded)."""
    while True:
        try:
            code, event_addr, raw = dm_events.get_nowait()
        except queue.Empty:
            return
        if code == EVENT_PCM_DATA and event_addr == addr and raw:
            frames.append(raw)


def print_summary(stats, gates) -> bool:
    print("\n=== 汇总 ===")
    print(f"采集源: {stats.get('source')}；时长 {stats.get('seconds', 0):g}s"
          + ("（已回退设备麦克风）" if stats.get("fallback") else ""))
    if stats.get("device"):
        print(f"回退设备: {stats.get('device')}")
    print(f"PCM: {stats.get('frames', 0)} 帧 / {stats.get('bytes', 0)} 字节；"
          f"rms={stats.get('rms', 0)} window_rms_max={stats.get('window_rms_max', 0)} "
          f"peak={stats.get('peak', 0)}")
    if stats.get("expect_tone_hz"):
        print(f"主频: measured={stats.get('tone_hz')}Hz "
              f"expected={stats['expect_tone_hz']:g}Hz")
    print(f"rc: start={stats.get('start_rc')} stop={stats.get('stop_rc')} "
          f"destroy={stats.get('destroy_rc')} "
          f"stop_record={stats.get('stop_record_rc')}")
    if stats.get("start_error"):
        print(f"start 错误: {stats['start_error']}")
    if stats.get("wav_path"):
        print(f"WAV: {stats['wav_path']}")
    if stats.get("wav_error"):
        print(f"WAV 错误: {stats['wav_error']}")
    if stats.get("cleanup_errors"):
        print(f"绑定异常: {'; '.join(stats['cleanup_errors'])}")
    print("\n门槛:")
    for name, passed, detail in gates:
        print(f"  [{PASS if passed else FAIL}] {name}：{detail}")
    overall = bool(gates) and all(passed for _, passed, _ in gates)
    print(f"\n结论: {'全部门槛通过' if overall else '存在未通过门槛'}"
          f"（退出码 {0 if overall else 1}）")
    return overall


def main(argv=None) -> int:
    args = parse_args(argv)
    print("=== MSpeech UIdemo 采集库真机自测（mspeech-capture）===")
    invalid = validate_args(args)
    if invalid:
        print(f"[FAIL] {invalid}")
        return 1
    try:
        sdk_dir = pathlib.Path(args.sdk_dir) if args.sdk_dir else locate_sdk_dir()
    except FileNotFoundError as exc:
        print(f"[FAIL] 未找到 SDK 动态库产物: {exc}")
        return 1
    print(f"[sdk] 目录: {sdk_dir}")
    try:
        capture = CaptureLib(sdk_dir)
    except (OSError, AttributeError) as exc:
        print(f"[FAIL] 动态库加载失败: {exc}")
        return 1
    print(f"[sdk] ABI: capture={capture.abi_version()}")

    try:
        perms = capture.check_permissions()
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] check_permissions 失败: {exc}")
        return 1
    print(f"[perm] microphone={perms.get('microphone')} "
          f"screen_capture={perms.get('screen_capture')}")
    if args.source in ("loopback", "mix") and perms.get("screen_capture") != "granted":
        print(f"[warn] 屏幕录制权限未授权：start 将以 -33 拒绝；"
              f"{capture_permission_guidance(args.source)}")

    out_dir = pathlib.Path(__file__).resolve().parent / "logs"
    stats = {
        "source": args.source, "wav_source": args.source, "seconds": args.seconds,
        "start_rc": None, "start_error": "", "stop_rc": None, "destroy_rc": None,
        "stop_record_rc": None, "device": None, "fallback": False,
        "frames": 0, "bytes": 0, "rms": 0, "window_rms_max": 0, "peak": 0,
        "expect_tone_hz": args.expect_tone_hz, "tone_hz": None, "probe": None,
        "wav_path": None, "wav_error": None, "events": [], "cleanup_errors": [],
    }
    try:
        run_capture(capture, args, stats, out_dir)
        if stats["start_rc"] == -33:
            print(f"[FAIL] 权限不足：{capture_permission_guidance(args.source)}")
        if (stats["start_rc"] not in (None, 0)
                and capture_fallback_allowed(args.source, stats["start_rc"],
                                             args.device_mic_fallback)):
            print(f"[warn] 本机麦克风启动失败（rc={stats['start_rc']}）："
                  "--device-mic-fallback 启用，回退设备麦克风（dm.start_record）")
            run_device_mic_fallback(sdk_dir, args, stats, out_dir)
        elif (stats["start_rc"] not in (None, 0) and args.source == "mic"
                and not args.device_mic_fallback):
            print("[提示] 本机无可用麦克风时可连接设备后加 --device-mic-fallback "
                  "回退设备麦克风")
        gates = capture_gates(stats)
        return 0 if print_summary(stats, gates) else 1
    except KeyboardInterrupt:
        print("\n[中断] Ctrl+C")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
