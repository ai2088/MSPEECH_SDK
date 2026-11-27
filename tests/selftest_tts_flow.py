#!/usr/bin/env python3
# -*- encoding: utf-8 -*-
"""UIdemo TTS synthesis flow self-test (no UI): real cloud + default output device.

Usage:
  python tests/selftest_tts_flow.py [--ready-timeout 30] [--synth-timeout 120]
                                     [--playback-timeout 120] [--keep-wav 5]

Prerequisites: the mspeech_sdk artifacts include `libmspeech_tts.*`; one ready device is
connected and paired (the TTS auth context serial_no comes from the device-manager
process-level device table; with no device, start/play/audition are rejected with -31 —
the script reports results grouped by failure cause).

Steps (each step is an independent gate):
  1. Fetch the speaker list (print the first 3; `is_local_fallback=true` means the cloud is unreachable);
  2. Audition the first speaker (stop settles after playback_state=started);
  3. Synthesis only of a 200-character text → PCM via the audio callback is written to `tests/logs/tts_selftest_*.wav`
     (verify audio duration > 0);
  4. Play a long text: started → pause 1s → resume → completed;
  5. Stop playback mid-way (verify no residue: a second stop returns -21, and no late completed).

Exit code: 0 if all gates pass; otherwise 1 (Ctrl+C 130); [SKIP] lines do not count toward the gates.
"""
from __future__ import annotations

import argparse
import ctypes as c
import json
import pathlib
import queue
import sys
import threading
import time
import wave

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from constants import (
    TTS_EVENT_COMPLETE,
    TTS_EVENT_ERROR,
    VOICE_SEEK_READY_SECONDS,
    console_marks,
)
from sdk_loader import (
    DeviceManagerLib,
    DmConfig,
    TtsLib,
    has_ble_library,
    locate_sdk_dir,
)
from selftest_voice_flow import _drain_discard, cleanup, wait_ready_device

PASS, FAIL = console_marks()

AUDITION_TIMEOUT_SECONDS = 30.0   # Audition: budget for auth/synthesis/playback startup
PLAYBACK_TIMEOUT_SECONDS = 120.0  # Play the full text (including synthesis)
SYNTH_TIMEOUT_SECONDS = 120.0     # 200-character synthesis only (chunked serially, network budget)
PAUSE_HOLD_SECONDS = 1.0          # Pause hold duration
STOP_RESIDUE_GRACE_SECONDS = 2.0  # Window for observing a late completed after stop
SETTLE_TIMEOUT_SECONDS = 5.0      # Wait for the core to return to Idle after COMPLETE (avoids -28)
WAV_KEEP = 5                      # Number of self-test WAVs to retain
PCM_SAMPLE_RATE = 16000

# 200+ character synthesis text (excerpt from Zhang Ruoxu's "Spring River in the Flower Moon Night", 208 characters).
SYNTH_TEXT = (
    "春江潮水连海平，海上明月共潮生。滟滟随波千万里，何处春江无月明！"
    "江流宛转绕芳甸，月照花林皆似霰。空里流霜不觉飞，汀上白沙看不见。"
    "江天一色无纤尘，皎皎空中孤月轮。江畔何人初见月？江月何年初照人？"
    "人生代代无穷已，江月年年望相似。不知江月待何人，但见长江送流水。"
    "白云一片去悠悠，青枫浦上不胜愁。谁家今夜扁舟子？何处相思明月楼？"
    "可怜楼上月裴回，应照离人妆镜台。玉户帘中卷不去，捣衣砧上拂还来。"
    "此时相望不相闻，愿逐月华流照君。"
)
PLAYBACK_TEXT = "这是语音合成播放控制测试，用于验证暂停、继续与停止功能是否正常工作。"
AUDITION_FALLBACK_TEXT = "你好，这是发音人试听。"

ERROR_CLASSES = {
    -12: "TIMEOUT（会话收尾超时）",
    -13: "PARAM（参数/请求非法）",
    -20: "HANDLE（句柄非法）",
    -21: "CONVERGED（会话已自然退出）",
    -28: "BUSY（同句柄会话运行中）",
    -30: "NETWORK（云端不可达）",
    -31: "AUTH/DEVICE（鉴权上下文缺失：无就绪设备或 dm 库缺失）",
    -32: "AUDIO（默认输出设备打开失败）",
}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="UIdemo TTS 合成流程自测（无 UI，真实设备）")
    parser.add_argument("--ready-timeout", type=float, default=float(VOICE_SEEK_READY_SECONDS),
                        help=f"等待设备就绪上限秒（默认 {VOICE_SEEK_READY_SECONDS}）")
    parser.add_argument("--synth-timeout", type=float, default=SYNTH_TIMEOUT_SECONDS,
                        help=f"仅合成等待 complete 上限秒（默认 {SYNTH_TIMEOUT_SECONDS:g}）")
    parser.add_argument("--playback-timeout", type=float, default=PLAYBACK_TIMEOUT_SECONDS,
                        help=f"播放等待 completed 上限秒（默认 {PLAYBACK_TIMEOUT_SECONDS:g}）")
    parser.add_argument("--keep-wav", type=int, default=WAV_KEEP,
                        help=f"自测 WAV 保留数量（默认 {WAV_KEEP}）")
    return parser.parse_args(argv)


def classify(rc) -> str:
    """Error code → failure cause classification (unknown codes are output as-is)."""
    return ERROR_CLASSES.get(rc, f"rc={rc}")


class TtsSession:
    """Single-handle event/audio collector: callbacks only write to memory; the main thread consumes via pump (no UI)."""

    def __init__(self):
        self.events: queue.Queue = queue.Queue()
        self.audio_frames: list[bytes] = []
        self._audio_lock = threading.Lock()

    def reset(self):
        _drain_discard(self.events)
        with self._audio_lock:
            self.audio_frames = []

    def on_event(self, kind, json_bytes, _user):
        self.events.put((kind, bytes(json_bytes) if json_bytes else b""))

    def on_audio(self, data, size, _user):
        raw = c.string_at(data, size) if data and size else b""
        if raw:
            with self._audio_lock:
                self.audio_frames.append(raw)

    def take_audio(self) -> bytes:
        with self._audio_lock:
            frames, self.audio_frames = self.audio_frames, []
        return b"".join(frames)


def wait_event(session, predicate, timeout, stats):
    """Wait for the first event satisfying predicate(kind, msg); event counts and errors are recorded along the way."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            kind, raw = session.events.get(timeout=0.05)
        except queue.Empty:
            continue
        try:
            msg = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            msg = {}
        action = str(msg.get("action") or "")
        if action:
            stats["actions"][action] = stats["actions"].get(action, 0) + 1
        if kind == TTS_EVENT_ERROR or action == "error":
            stats["errors"].append({"code": msg.get("code"), "data": str(msg.get("data"))})
        if predicate(kind, msg):
            return msg
    return None


def settle_session(tts, handle, timeout=SETTLE_TIMEOUT_SECONDS):
    """Session teardown barrier: poll stop until -21 (core is back to Idle) to avoid -28 on the next step.

    The COMPLETE event arrives before the core done branch: an immediate start/play may hit -28; stop is idempotent
    (-21 = no session left; 0 = cancelled an already-finished task); once the loop probes -21, the core is Idle.
    """
    deadline = time.monotonic() + timeout
    rc = None
    while time.monotonic() < deadline:
        rc = tts.stop(handle)
        if rc == -21:
            return rc
        time.sleep(0.1)
    return rc


def prune_selftest_wavs(directory: pathlib.Path, keep: int) -> None:
    """Retain the most recent keep `tts_selftest_*.wav` files (delete the oldest by mtime); failures are silent."""
    try:
        files = sorted(directory.glob("tts_selftest_*.wav"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for stale in (files[:-keep] if keep > 0 else files):
        try:
            stale.unlink()
        except OSError:
            pass


def run_speakers(tts, stats, gates):
    """Step 1: fetch the speaker list; returns the list (returns [] on failure)."""
    print("\n=== 步骤 1/5：发音人列表 ===")
    started = time.monotonic()
    try:
        code, payload = tts.get_speakers_json()
    except Exception as exc:  # noqa: BLE001
        gates.append(("发音人列表调用成功", False, f"异常: {exc}"))
        return []
    elapsed_ms = int((time.monotonic() - started) * 1000)
    speakers = payload.get("speakers") if isinstance(payload, dict) else []
    speakers = speakers if isinstance(speakers, list) else []
    fallback = bool(payload.get("is_local_fallback")) if isinstance(payload, dict) else True
    for speaker in speakers[:3]:
        print(f"  [{speaker.get('index')}] {speaker.get('display_name')} / "
              f"{speaker.get('gender')} / {speaker.get('display_language')} / "
              f"{speaker.get('vcn')}")
    print(f"  total={len(speakers)} is_local_fallback={fallback} dur_ms={elapsed_ms}")
    stats["speakers"] = len(speakers)
    stats["fallback"] = fallback
    gates.append(("发音人列表 code==0 且非空", code == 0 and bool(speakers),
                  f"code={code} total={len(speakers)}"))
    gates.append(("发音人配置来自云端（非本地回退）", code == 0 and not fallback,
                  "is_local_fallback=true（云端不可达）" if fallback else "cloud"))
    return speakers


def run_audition(tts, handle, session, stats, index, timeout, gates):
    """Step 2: audition index; stop settles after started. Returns whether to continue."""
    print(f"\n=== 步骤 2/5：试听 speaker {index} ===")
    session.reset()
    stats["errors"] = []
    rc = tts.audition(handle, index)
    if rc == -13:
        # This speaker has no audition_text: fall back to a custom audition text (still audition semantics).
        print("  [warn] 该发音人无默认试听文本，改用自定义文本重试")
        rc = tts.audition(handle, index, AUDITION_FALLBACK_TEXT)
    print(f"  [tts] audition rc={rc}" + ("" if rc == 0 else f"（{classify(rc)}: {tts.last_error()}）"))
    if rc != 0:
        gates.append((f"试听 rc==0（speaker {index}）", False, classify(rc)))
        return False
    started = wait_event(
        session, lambda kind, msg: msg.get("state") == "started", timeout, stats)
    gates.append(("试听 playback_state=started", started is not None,
                  f"actions={stats['actions']}"))
    stop_rc = tts.stop(handle)
    print(f"  [tts] stop rc={stop_rc}")
    gates.append(("试听停止收敛（stop 0/-21）", stop_rc in (0, -21), f"rc={stop_rc}"))
    settle_session(tts, handle)
    session.reset()
    return started is not None


def run_synthesize(tts, handle, session, stats, index, text, timeout, out_dir, keep_wav, gates):
    """Step 3: synthesis only of 200 characters → WAV (duration > 0). Returns whether to continue."""
    print(f"\n=== 步骤 3/5：仅合成 {len(text)} 字 → WAV ===")
    session.reset()
    stats["errors"] = []
    rc = tts.start(handle, {"text": text, "speaker_index": index})
    print(f"  [tts] start rc={rc}" + ("" if rc == 0 else f"（{classify(rc)}: {tts.last_error()}）"))
    if rc != 0:
        gates.append((f"仅合成 start rc==0（{len(text)} 字）", False, classify(rc)))
        return False
    complete = wait_event(session, lambda kind, _msg: kind == TTS_EVENT_COMPLETE, timeout, stats)
    if complete is None:
        gates.append(("合成 complete 事件", False, f"超时 {timeout:g}s"))
        settle_session(tts, handle)
        return False
    frames = session.take_audio()
    sample_bytes = len(frames) - (len(frames) % 2)
    seconds = sample_bytes / 2 / PCM_SAMPLE_RATE
    out_dir.mkdir(parents=True, exist_ok=True)
    name = (f"tts_selftest_{time.strftime('%Y%m%d_%H%M%S')}"
            f"_{int(time.time() * 1000) % 1000:03d}.wav")
    path = out_dir / name
    try:
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(PCM_SAMPLE_RATE)
            wav.writeframes(frames[:sample_bytes])
    except (OSError, wave.Error) as exc:
        gates.append(("合成 PCM 落 WAV", False, f"写盘失败: {exc}"))
        return False
    prune_selftest_wavs(out_dir, keep_wav)
    with wave.open(str(path), "rb") as wav:
        wav_frames = wav.getnframes()
    duration = wav_frames / PCM_SAMPLE_RATE
    print(f"  [wav] {path} bytes={len(frames)} frames={wav_frames} duration={duration:.2f}s")
    print(f"  [tts] complete segments={complete.get('segments')} "
          f"audio_ms={complete.get('audio_ms')} progress="
          f"{stats['actions'].get('segment_progress', 0)}")
    stats["wav"] = str(path)
    stats["audio_seconds"] = duration
    gates.append((f"合成 PCM 时长 > 0（{len(text)} 字）", duration > 0,
                  f"{duration:.2f}s / {len(frames)} 字节"))
    gates.append(("无合成 ERROR 事件", not stats["errors"],
                  f"{len(stats['errors'])} 条" + (f"：{stats['errors'][:2]}" if stats["errors"] else "")))
    settle_session(tts, handle)
    return duration > 0


def run_playback(tts, handle, session, stats, index, text, timeout, gates):
    """Step 4: play → pause 1s → resume → completed. Returns whether to continue."""
    print("\n=== 步骤 4/5：播放 + 暂停/继续 ===")
    session.reset()
    stats["errors"] = []
    rc = tts.play(handle, {"text": text, "speaker_index": index})
    print(f"  [tts] play rc={rc}" + ("" if rc == 0 else f"（{classify(rc)}: {tts.last_error()}）"))
    if rc != 0:
        gates.append(("播放 play rc==0", False, classify(rc)))
        return False
    started = wait_event(session, lambda kind, msg: msg.get("state") == "started", timeout, stats)
    gates.append(("播放 playback_state=started", started is not None,
                  f"actions={stats['actions']}"))
    if started is None:
        settle_session(tts, handle)
        return False

    time.sleep(PAUSE_HOLD_SECONDS)
    pause_rc = tts.pause_playback()
    paused = wait_event(session, lambda kind, msg: msg.get("state") == "paused", 5.0, stats)
    print(f"  [tts] pause rc={pause_rc} elapsed={PAUSE_HOLD_SECONDS:g}s paused_event={paused is not None}")
    gates.append(("暂停 rc==0 且收到 paused 事件", pause_rc == 0 and paused is not None,
                  f"rc={pause_rc} paused={paused is not None}"))
    time.sleep(0.5)
    resume_rc = tts.resume_playback()
    resumed = wait_event(session, lambda kind, msg: msg.get("state") == "resumed", 5.0, stats)
    print(f"  [tts] resume rc={resume_rc} resumed_event={resumed is not None}")
    gates.append(("继续 rc==0 且收到 resumed 事件", resume_rc == 0 and resumed is not None,
                  f"rc={resume_rc} resumed={resumed is not None}"))
    completed = wait_event(session, lambda kind, msg: msg.get("state") == "completed",
                           timeout, stats)
    print(f"  [tts] completed={completed is not None}")
    gates.append(("播放自然 completed", completed is not None,
                  f"actions={stats['actions']}"))
    gates.append(("无播放 ERROR 事件", not stats["errors"],
                  f"{len(stats['errors'])} 条" + (f"：{stats['errors'][:2]}" if stats["errors"] else "")))
    settle_session(tts, handle)
    return completed is not None


def run_stop_mid_playback(tts, handle, session, stats, index, text, timeout, gates):
    """Step 5: stop playback mid-way (no residue)."""
    print("\n=== 步骤 5/5：停止中途播放（无残留） ===")
    session.reset()
    stats["errors"] = []
    rc = tts.play(handle, {"text": text, "speaker_index": index})
    print(f"  [tts] play rc={rc}" + ("" if rc == 0 else f"（{classify(rc)}: {tts.last_error()}）"))
    if rc != 0:
        gates.append(("停止用例 play rc==0", False, classify(rc)))
        return False
    started = wait_event(session, lambda kind, msg: msg.get("state") == "started", timeout, stats)
    if started is None:
        gates.append(("停止用例 playback_state=started", False, "等待超时"))
        settle_session(tts, handle)
        return False
    time.sleep(PAUSE_HOLD_SECONDS)
    stop_rc = tts.stop(handle)
    stopped = wait_event(session, lambda kind, msg: msg.get("state") == "stopped", 5.0, stats)
    second_rc = tts.stop(handle)
    print(f"  [tts] stop rc={stop_rc}（stopped_event={stopped is not None}），"
          f"二次 stop rc={second_rc}")
    gates.append(("中途停止 stop rc==0", stop_rc == 0, f"rc={stop_rc}"))
    gates.append(("停止后二次 stop 回 -21（无残留会话）", second_rc == -21, f"rc={second_rc}"))

    # Residue window: no completed may arrive after stop (playback has flushed the unplayed buffer).
    residue = wait_event(
        session,
        lambda kind, msg: msg.get("state") == "completed",
        STOP_RESIDUE_GRACE_SECONDS, stats)
    gates.append((f"停止后 {STOP_RESIDUE_GRACE_SECONDS:g}s 内无迟到 completed",
                  residue is None, "收到迟到 completed" if residue else "无"))
    settle_session(tts, handle)
    return stop_rc == 0 and second_rc == -21


def print_summary(stats, gates):
    print("\n=== 汇总 ===")
    print(f"发音人: {stats.get('speakers', 0)} 人"
          f"（is_local_fallback={stats.get('fallback')}）")
    if stats.get("wav"):
        print(f"合成 WAV: {stats['wav']}（{stats.get('audio_seconds', 0):.2f}s）")
    print(f"事件动作计数: "
          f"{', '.join(f'{k}:{v}' for k, v in sorted(stats['actions'].items())) or '无'}")
    if stats["errors"]:
        print(f"库 ERROR 事件: {stats['errors'][:5]}")
    print("\n门槛:")
    for name, passed, detail in gates:
        print(f"  [{PASS if passed else FAIL}] {name}：{detail}")
    overall = all(passed for _, passed, _ in gates)
    print(f"\n结论: {'全部门槛通过' if overall else '存在未通过门槛'}"
          f"（退出码 {0 if overall else 1}）")
    return overall


def main(argv=None) -> int:
    args = parse_args(argv)
    print("=== MSpeech UIdemo TTS 合成流程自测（无 UI，真实云端 + 默认输出设备）===")
    try:
        sdk_dir = locate_sdk_dir()
    except FileNotFoundError as exc:
        print(f"[FAIL] 未找到 SDK 动态库产物: {exc}")
        return 1
    print(f"[sdk] 目录: {sdk_dir}")

    try:
        dm = DeviceManagerLib(sdk_dir)
        tts = TtsLib(sdk_dir)
    except (OSError, AttributeError) as exc:
        print(f"[FAIL] 动态库加载失败: {exc}")
        return 1
    print(f"[sdk] ABI: dm={dm.abi_version()} tts={tts.abi_version()}")
    out_dir = pathlib.Path(__file__).resolve().parent / "logs"

    dm_events: queue.Queue = queue.Queue()

    def on_dm_event(code, data, size, addr, _user):
        addr_s = addr.decode("utf-8", "replace") if addr else ""
        raw = c.string_at(data, size) if data and size else b""
        dm_events.put((code, addr_s, raw))

    ble = has_ble_library(sdk_dir)
    config = DmConfig(device_names=None, paired_only=1, enable_usb=1,
                      enable_ble=1 if ble else 0, usb_scan_interval_ms=0, flags=1)
    print(f"[dm] BLE 兄弟库: {'内建' if ble else '未包含（USB-only）'}")

    dm_handle = None
    tts_handle = None
    session = TtsSession()
    stats = {"actions": {}, "errors": [], "speakers": 0, "fallback": None,
             "wav": None, "audio_seconds": 0.0}
    gates: list[tuple[str, bool, str]] = []
    try:
        try:
            dm_handle = dm.create(config, on_dm_event)
        except RuntimeError as exc:
            print(f"[FAIL] dm create 失败: {exc}")
            return 1
        rc = dm.start(dm_handle)
        if rc != 0:
            print(f"[FAIL] dm start rc={rc}: {dm.last_error()}")
            return 1
        print("[dm] start 成功，等待就绪设备（TTS 鉴权 serial_no 依赖设备表）…")

        addr = wait_ready_device(dm, dm_handle, dm_events, args.ready_timeout)
        if addr is None:
            print(f"[FAIL] 未发现就绪设备（等待 {args.ready_timeout:g}s）：TTS 鉴权 "
                  "serial_no 为空，start/play/audition 将以 -31 拒绝。")
            print("       请连接已配对接收器/USB 设备后重试；本脚本不伪造通过。")
            gates.append(("找到就绪设备（快照含 product_no+mac）", False,
                          f"超时 {args.ready_timeout:g}s（失败分类 AUTH/DEVICE -31）"))
            print_summary(stats, gates)
            return 1
        print(f"[ready] 就绪设备: {addr}")

        try:
            tts_handle = tts.create({}, session.on_event, session.on_audio)
        except RuntimeError as exc:
            print(f"[FAIL] tts create 失败: {exc}")
            return 1

        speakers = run_speakers(tts, stats, gates)
        if speakers:
            index = int(speakers[0].get("index", 0))
            ok = run_audition(tts, tts_handle, session, stats, index,
                              AUDITION_TIMEOUT_SECONDS, gates)
            if ok:
                ok = run_synthesize(tts, tts_handle, session, stats, index, SYNTH_TEXT,
                                    args.synth_timeout, out_dir, args.keep_wav, gates)
            if ok:
                ok = run_playback(tts, tts_handle, session, stats, index, PLAYBACK_TEXT,
                                  args.playback_timeout, gates)
            if ok:
                run_stop_mid_playback(tts, tts_handle, session, stats, index, PLAYBACK_TEXT,
                                      args.playback_timeout, gates)
        return 0 if print_summary(stats, gates) else 1
    except KeyboardInterrupt:
        print("\n[中断] Ctrl+C，正在清理句柄与设备管理器…")
        return 130
    finally:
        if tts_handle is not None:
            try:
                settle_session(tts, tts_handle)
                tts.destroy(tts_handle)
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] tts 清理失败: {exc}", file=sys.stderr)
        cleanup(dm, dm_handle)
        _drain_discard(dm_events)


if __name__ == "__main__":
    raise SystemExit(main())
