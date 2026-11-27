#!/usr/bin/env python3
# -*- encoding: utf-8 -*-
"""Meeting-page real-device self-test: device microphone → cloud RTASR real-time transcription.

Usage:
  python tests/selftest_meeting_flow.py [--seconds 15] [--language cn|en]
       [--role-type 1|2] [--ready-timeout 30] [--sdk-dir PATH]

Prerequisites: the mspeech_sdk artifacts include `libmspeech_voice.*`; one ready device is connected and paired;
the real cloud is reachable (the RTASR auth context serial_no comes from the device-manager process-level device table;
with no device, start is rejected with -31 — the script outputs results classified by failure reason and does not fake a pass).

Steps (each step is an independent gate):
  1. Wait for a ready device (snapshot includes product_no+mac);
  2. dm.start_record + rtasr session create/start (language/role_type from the arguments);
  3. Capture for --seconds seconds: PCM from dm event 1002 is written directly to `rtasr.put_audio`;
  4. end → stop (timed ≤5s) → grace period for late final (handle valid before destroy) → destroy
     → dm.stop_record;
  5. Write `tests/logs/meeting_selftest_<ts>.txt` (each line = one final sub-segment; an empty list is not written to disk).

Gates: start rc=0; final sub-segments ≥1; stop converges ≤5s; exported TXT is non-empty and line count = segment count;
no put_audio failures; cleanup calls raise no binding exceptions.
Exit code: 0 when all gates pass; otherwise 1 (Ctrl+C 130).
"""
from __future__ import annotations

import argparse
import ctypes as c
import json
import pathlib
import queue
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from constants import (
    MEETING_LANGUAGES,
    MEETING_ROLE_TYPES,
    VOICE_EVENT_ERROR,
    VOICE_EVENT_RESULT,
    VOICE_SEEK_READY_SECONDS,
    console_marks,
    VOICE_SELFTEST_RECORD_SECONDS,
    meeting_export_line,
)
from sdk_loader import (
    DeviceManagerLib,
    DmConfig,
    VoiceLib,
    has_ble_library,
    locate_sdk_dir,
)
from selftest_voice_flow import (
    _drain_discard,
    _fmt_counts,
    _safe_rc,
    cleanup,
    pump_dm,
    wait_ready_device,
)

PASS, FAIL = console_marks()

STOP_CONVERGE_SECONDS = 5.0   # Upper limit of the stop convergence gate
TAIL_DRAIN_SECONDS = 0.6      # Wait for enqueued trailing audio to drain before end
POST_STOP_GRACE_SECONDS = 2.0  # Window for collecting late finals after stop and before destroy
EXPORT_KEEP = 5               # Number of self-test TXT files to keep

ERROR_CLASSES = {
    -12: "TIMEOUT（会话收尾超时）",
    -13: "PARAM（参数/请求非法）",
    -20: "HANDLE（句柄非法）",
    -21: "NOT_STARTED（未运行）",
    -28: "BUSY（同句柄会话运行中）",
    -29: "AUTH（云端鉴权失败）",
    -30: "NETWORK（云端不可达）",
    -31: "DEVICE（鉴权上下文缺失：无就绪设备或 dm 库缺失）",
    -99: "UNKNOWN（未知错误）",
}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="UIdemo 会议转写真机自测（设备麦克风 + 云端 RTASR）")
    parser.add_argument("--seconds", type=float,
                        default=float(VOICE_SELFTEST_RECORD_SECONDS),
                        help=f"采集时长秒（默认 {VOICE_SELFTEST_RECORD_SECONDS}）")
    parser.add_argument("--language", default="cn",
                        help="转写语言 cn|en（默认 cn）")
    parser.add_argument("--role-type", type=int, default=1,
                        help="role_type 1 通用 | 2 客服（默认 1）")
    parser.add_argument("--ready-timeout", type=float,
                        default=float(VOICE_SEEK_READY_SECONDS),
                        help=f"等待设备就绪上限秒（默认 {VOICE_SEEK_READY_SECONDS}）")
    parser.add_argument("--sdk-dir", type=pathlib.Path, default=None,
                        help="SDK 动态库目录（默认自动定位 sdk）")
    return parser.parse_args(argv)


def validate_args(args) -> str | None:
    """Argument validity; returns the reason on invalid input (main exits 1 with [FAIL], not argparse's exit 2)."""
    languages = [value for _, value in MEETING_LANGUAGES]
    if args.language not in languages:
        return f"非法 --language {args.language!r}；可选: {', '.join(languages)}"
    roles = [value for _, value in MEETING_ROLE_TYPES]
    if args.role_type not in roles:
        return f"非法 --role-type {args.role_type}；可选: {', '.join(map(str, roles))}"
    if args.seconds <= 0:
        return f"非法 --seconds={args.seconds:g}（需 > 0）"
    return None


def classify(rc) -> str:
    """Error code → failure reason classification (unknown codes are output as-is)."""
    return ERROR_CLASSES.get(rc, f"rc={rc}")


def final_line(msg) -> str:
    """final sub-segment → display/export line (format unified in constants; do not duplicate the format string)."""
    return meeting_export_line(msg.get("bg", 0), msg.get("spk"),
                               str(msg.get("rawText") or ""))


def prune_selftest_exports(directory: pathlib.Path, keep: int) -> None:
    """Keep the most recent `keep` `meeting_selftest_*.txt` files (delete the oldest by mtime); failures are silent."""
    try:
        files = sorted(directory.glob("meeting_selftest_*.txt"),
                       key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for stale in (files[:-keep] if keep > 0 else files):
        try:
            stale.unlink()
        except OSError:
            pass


def write_export(finals, out_dir: pathlib.Path):
    """Write `meeting_selftest_<ts>.txt` (each line = one final sub-segment).

    An empty list is not written to disk (to avoid leaving an empty file) and returns `(None, "", None)`; the gate treats this as a failure.
    Returns `(path, content, error)`.
    """
    if not finals:
        return None, "", None
    content = "".join(final_line(msg) + "\n" for msg in finals)
    name = (f"meeting_selftest_{time.strftime('%Y%m%d_%H%M%S')}"
            f"_{int(time.time() * 1000) % 1000:03d}.txt")
    path = out_dir / name
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    except OSError as exc:
        return path, content, str(exc)
    prune_selftest_exports(out_dir, EXPORT_KEEP)
    return path, content, None


def meeting_gates(stats, path, content, export_error):
    """Gates → `[(name, passed, description)]` (aligned with `selftest_voice_flow.flow_gates`)."""
    start_rc = stats["start_rc"]
    stop_seconds = stats["stop_seconds"]
    stop_ok = (stats["stop_rc"] in (0, -21) and stop_seconds is not None
               and stop_seconds <= STOP_CONVERGE_SECONDS)
    export_lines = content.splitlines()
    export_ok = (path is not None and export_error is None and path.is_file()
                 and path.stat().st_size > 0
                 and len(export_lines) == len(stats["finals"]))
    if path is None:
        export_detail = "无 final 子段，未写导出文件"
    elif export_error:
        export_detail = f"错误: {export_error}"
    else:
        export_detail = f"行数={len(export_lines)}/{len(stats['finals'])}"
    put_errors = stats["put_audio_errors"]
    cleanup_errors = stats["cleanup_errors"]
    return [
        ("rtasr start rc==0", start_rc == 0,
         f"rc={start_rc}" + ("" if start_rc == 0 else f"（{classify(start_rc)}）")),
        ("final 子段 ≥1（status==1）", len(stats["finals"]) >= 1,
         f"{len(stats['finals'])} 段"),
        (f"stop 收敛 ≤{STOP_CONVERGE_SECONDS:g}s", stop_ok,
         f"rc={stats['stop_rc']} 用时 "
         + (f"{stop_seconds:.2f}s" if stop_seconds is not None else "N/A")),
        ("导出 TXT 非空且行数=段数", export_ok, export_detail),
        ("put_audio 无失败", not put_errors, f"{len(put_errors)} 次"),
        ("清理调用无绑定异常", not cleanup_errors,
         f"{len(cleanup_errors)} 条"
         + (f"：{cleanup_errors[:3]}" if cleanup_errors else "")),
    ]


def run_meeting(dm, voice, dm_handle, addr, args, dm_events, out_dir):
    """Run one meeting transcription session (capture → wrap-up → export); returns (stats, gates)."""
    stats = {
        "addr": addr, "language": args.language, "role_type": args.role_type,
        "seconds": args.seconds,
        "start_record_rc": None, "start_rc": None, "end_rc": None, "stop_rc": None,
        "stop_seconds": None, "destroy_rc": None, "stop_record_rc": None,
        "cleanup_errors": [],
        "pcm_frames": 0, "pcm_bytes": 0, "put_audio_errors": [],
        "dm_event_counts": {}, "voice_event_counts": {}, "voice_actions": {},
        "voice_errors": [], "result_count": 0, "status_counts": {},
        "finals": [], "export_path": None,
    }

    def on_voice_event(kind, raw, _user):
        """RTASR event callback (engine dispatch thread): stores into memory only; the main thread consumes everything after wrap-up."""
        stats["voice_event_counts"][kind] = stats["voice_event_counts"].get(kind, 0) + 1
        try:
            msg = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            msg = {}
        action = str(msg.get("action") or "")
        if action:
            stats["voice_actions"][action] = stats["voice_actions"].get(action, 0) + 1
        if kind == VOICE_EVENT_ERROR or action == "error":
            stats["voice_errors"].append(
                {"code": msg.get("code"), "data": str(msg.get("data") or "")})
            return
        if kind != VOICE_EVENT_RESULT and action != "result":
            return
        status = msg.get("status")
        stats["result_count"] += 1
        stats["status_counts"][status] = stats["status_counts"].get(status, 0) + 1
        if status == 1:
            # final sub-segments split from a complete frame (type=0): one frame may contain multiple spk sub-segments; record each as evidence.
            stats["finals"].append(msg)

    print(f"\n=== 会议转写会话 @ {addr}（language={args.language} "
          f"role_type={args.role_type} 采集 {args.seconds:g}s）===")
    _drain_discard(dm_events)  # Discard residual events from ready-wait/previous session

    session_handle = None
    record_active = False
    destroyed = False
    try:
        _safe_rc(stats, "start_record_rc", "dm.start_record",
                 dm.start_record, dm_handle, addr)
        print(f"  [dm] start_record rc={stats['start_record_rc']}")
        if stats["start_record_rc"] != 0:
            return stats, [("dm.start_record rc==0", False,
                            f"rc={stats['start_record_rc']}: {dm.last_error()}")]
        record_active = True

        try:
            session_handle = voice.create(
                "rtasr",
                {"language": args.language, "role_type": args.role_type},
                on_voice_event)
        except Exception as exc:  # noqa: BLE001 binding-layer exceptions are truthfully recorded as failures
            return stats, [("rtasr start rc==0", False, f"create 异常: {exc}")]
        _safe_rc(stats, "start_rc", "rtasr start", voice.start, "rtasr", session_handle)
        print(f"  [voice] rtasr create/start rc={stats['start_rc']}")
        if stats["start_rc"] != 0:
            return stats, [("rtasr start rc==0", False,
                            f"rc={stats['start_rc']}（{classify(stats['start_rc'])}）: "
                            f"{voice.last_error()}")]

        def forward(frame):
            return voice.put_audio("rtasr", session_handle, frame)

        record_deadline = time.monotonic() + args.seconds
        while time.monotonic() < record_deadline:
            pump_dm(dm_events, addr, stats, forward)
            time.sleep(0.005)
        print(f"  [rec] 采集 {args.seconds:g}s：PCM {stats['pcm_frames']} 帧 / "
              f"{stats['pcm_bytes']} 字节，final 子段 {len(stats['finals'])} 条")

        # Drain trailing audio before end: all enqueued PCM is sent before the tail frame (engine send queue is FIFO).
        tail_deadline = time.monotonic() + TAIL_DRAIN_SECONDS
        while time.monotonic() < tail_deadline:
            pump_dm(dm_events, addr, stats, forward)
            time.sleep(0.01)

        _safe_rc(stats, "end_rc", "rtasr end", voice.end, "rtasr", session_handle)
        stop_started = time.monotonic()
        try:
            stats["stop_rc"] = voice.stop("rtasr", session_handle)
        except Exception as exc:  # noqa: BLE001 binding-layer exceptions are truthfully recorded as failures
            stats["cleanup_errors"].append(f"rtasr stop: {exc}")
            stats["stop_rc"] = None
        stats["stop_seconds"] = time.monotonic() - stop_started
        print(f"  [voice] end rc={stats['end_rc']}, stop rc={stats['stop_rc']} "
              f"用时 {stats['stop_seconds']:.2f}s")
        # destroy sets the stop signal and suppresses dispatch callbacks (c_api destroy semantics): late final
        # can only be collected before destroy, while the handle is still valid.
        time.sleep(POST_STOP_GRACE_SECONDS)
        _safe_rc(stats, "destroy_rc", "rtasr destroy",
                 voice.destroy, "rtasr", session_handle)
        destroyed = stats["destroy_rc"] is not None
        print(f"  [voice] destroy rc={stats['destroy_rc']}")

        _safe_rc(stats, "stop_record_rc", "dm.stop_record",
                 dm.stop_record, dm_handle, addr)
        record_active = False
        print(f"  [dm] stop_record rc={stats['stop_record_rc']}")

        _drain_discard(dm_events)
        for index, msg in enumerate(stats["finals"], start=1):
            print(f"  [final {index}] {final_line(msg)}")

        path, content, export_error = write_export(stats["finals"], out_dir)
        if path is None:
            print("  [export] 无 final 子段，未写导出文件")
        else:
            stats["export_path"] = str(path)
            print(f"  [export] {path}（行数 {len(content.splitlines())}）")
        return stats, meeting_gates(stats, path, content, export_error)
    finally:
        if record_active:
            try:
                dm.stop_record(dm_handle, addr)
            except Exception as exc:  # noqa: BLE001
                print(f"  [warn] 清理 stop_record 失败: {exc}", file=sys.stderr)
        if session_handle is not None and not destroyed:
            try:
                voice.stop("rtasr", session_handle)  # Ignore -21 when not running
            except Exception as exc:  # noqa: BLE001
                print(f"  [warn] 清理 stop 失败: {exc}", file=sys.stderr)
            try:
                voice.destroy("rtasr", session_handle)
            except Exception as exc:  # noqa: BLE001
                print(f"  [warn] 清理 destroy 失败: {exc}", file=sys.stderr)


def print_summary(stats, gates):
    print("\n=== 汇总 ===")
    print(f"设备: {stats.get('addr')}；language={stats.get('language')} "
          f"role_type={stats.get('role_type')}（采集 {stats.get('seconds', 0):g}s）")
    print(f"PCM: {stats.get('pcm_frames', 0)} 帧 / {stats.get('pcm_bytes', 0)} 字节；"
          f"dm 事件: {_fmt_counts(stats.get('dm_event_counts', {}))}")
    print(f"rc: start_record={stats.get('start_record_rc')} start={stats.get('start_rc')} "
          f"end={stats.get('end_rc')} stop={stats.get('stop_rc')} "
          f"destroy={stats.get('destroy_rc')} stop_record={stats.get('stop_record_rc')}"
          f"；put_audio 失败 {len(stats.get('put_audio_errors', []))} 次")
    print(f"voice: result={stats.get('result_count', 0)}"
          f"（status {_fmt_counts(stats.get('status_counts', {}))}），"
          f"final={len(stats.get('finals', []))}，"
          f"errors={len(stats.get('voice_errors', []))}")
    if stats.get("cleanup_errors"):
        print(f"绑定异常: {'; '.join(stats['cleanup_errors'])}")
    if stats.get("export_path"):
        print(f"导出 TXT: {stats['export_path']}")
    if stats.get("voice_errors"):
        print(f"库 ERROR 事件: {stats['voice_errors'][:5]}")
    print("\n门槛:")
    for name, passed, detail in gates:
        print(f"  [{PASS if passed else FAIL}] {name}：{detail}")
    overall = bool(gates) and all(passed for _, passed, _ in gates)
    print(f"\n结论: {'全部门槛通过' if overall else '存在未通过门槛'}"
          f"（退出码 {0 if overall else 1}）")
    return overall


def main(argv=None) -> int:
    args = parse_args(argv)
    print("=== MSpeech UIdemo 会议转写真机自测（设备麦克风 + 云端 RTASR）===")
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
        dm = DeviceManagerLib(sdk_dir)
        voice = VoiceLib(sdk_dir)
    except (OSError, AttributeError) as exc:
        print(f"[FAIL] 动态库加载失败: {exc}")
        return 1
    print(f"[sdk] ABI: dm={dm.abi_version()} voice={voice.abi_version()}")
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
        print("[dm] start 成功，等待就绪设备…")

        addr = wait_ready_device(dm, dm_handle, dm_events, args.ready_timeout)
        if addr is None:
            print(f"[FAIL] 无就绪设备（等待 {args.ready_timeout:g}s）：RTASR 鉴权上下文"
                  "缺失，start 将以 -31 拒绝。")
            print("       请连接已配对接收器/USB 设备后重试；本脚本不伪造通过。")
            stats = {"addr": None, "language": args.language,
                     "role_type": args.role_type, "seconds": args.seconds,
                     "finals": []}
            gated = [("找到就绪设备（快照含 product_no+mac）", False,
                      f"超时 {args.ready_timeout:g}s（失败分类 AUTH/DEVICE -31）")]
            print_summary(stats, gated)
            return 1
        print(f"[ready] 就绪设备: {addr}")

        stats, gates = run_meeting(dm, voice, dm_handle, addr, args, dm_events, out_dir)
        return 0 if print_summary(stats, gates) else 1
    except KeyboardInterrupt:
        print("\n[中断] Ctrl+C，正在清理会话与设备管理器…")
        return 130
    finally:
        cleanup(dm, dm_handle)
        _drain_discard(dm_events)


if __name__ == "__main__":
    raise SystemExit(main())
