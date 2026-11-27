#!/usr/bin/env python3
# -*- encoding: utf-8 -*-
"""UIdemo voice flow self-test (no UI): real device audio drives the IAT/AIUI and MT flows.

Usage:
  python tests/selftest_voice_flow.py [--flow a|b|all] [--record-seconds 15] [--ready-timeout 30]
                                       [--language <index>]

Pass criteria (exit code 0):
  - A ready device is found (snapshot contains product_no+mac)
  - <engine>_start returns 0 (not -31/-99)
  - PCM frames received during the run > 0
  - The stop/end flow must converge within the deadline
  - No voice ERROR events (ERROR means failure); in a quiet environment the number of result entries may be 0 (not a criterion)
  - flow b/all: the direct MT check must pass; -30/-31 (cloud/auth unreachable) prints [SKIP] and exits non-zero

--flow a : dictation flow only; b: translation flow only; all: a then b.
--language: recognition language index (see src/constants.VOICE_LANGUAGES; default 0 Mandarin):
  iat languages use the language/accent configuration, aiui dialects use the scene configuration; this parameter only affects recognition engine selection,
  the translation flow is unchanged.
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
    EVENT_PCM_DATA,
    VOICE_EVENT_ERROR,
    VOICE_EVENT_RESULT,
    VOICE_LANGUAGES,
    VOICE_SELFTEST_RECORD_SECONDS,
    VOICE_SEEK_READY_SECONDS,
    VOICE_TRANSLATE_FROM,
    VOICE_TRANSLATE_TO,
    console_marks,
    voice_engine_config,
    voice_language,
)
from sdk_loader import (
    DeviceManagerLib,
    DmConfig,
    TranslatorLib,
    VoiceLib,
    device_ready_keys,
    has_ble_library,
    join_translation,
    locate_sdk_dir,
)

IAT_WAIT_DEADLINE_SECONDS = 10.0  # Absolute upper bound for the wrap-up phase (including drain and stop grace)
IAT_STOP_DRAIN_SECONDS = 0.6     # Wait for the send queue to drain after stop_record and before end
IAT_POST_STOP_PUMP_SECONDS = 2.0  # Window for continuing to receive late events from the dispatch thread after stop returns
READY_POLL_SECONDS = 0.25         # Polling interval for ready-device snapshots
RAW_TEXT_KEEP = 50                # Upper limit on the number of rawText entries kept in the evidence
DIRECT_MT_TEXT = "你好，世界"      # Input for the direct MT check
MT_SKIP_CODES = (-30, -31)        # Translation unreachable: cloud error / missing auth context
PASS, FAIL = console_marks()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="UIdemo 语音流程自测（无 UI，真实设备）")
    parser.add_argument("--flow", choices=("a", "b", "all"), default="all",
                        help="a=仅听写；b=仅翻译；all=先 a 后 b（默认）")
    parser.add_argument("--record-seconds", type=float,
                        default=float(VOICE_SELFTEST_RECORD_SECONDS),
                        help=f"每段录音时长秒（默认 {VOICE_SELFTEST_RECORD_SECONDS}）")
    parser.add_argument("--ready-timeout", type=float,
                        default=float(VOICE_SEEK_READY_SECONDS),
                        help=f"等待设备就绪上限秒（默认 {VOICE_SEEK_READY_SECONDS}）")
    parser.add_argument("--language", type=int, default=0,
                        help="识别语言 index（见 src/constants.VOICE_LANGUAGES；"
                             "默认 0 普通话）")
    return parser.parse_args(argv)


def _fmt_counts(counts) -> str:
    return ", ".join(f"{key}:{value}" for key, value in sorted(counts.items())) or "无"


def _drain_discard(events):
    while True:
        try:
            events.get_nowait()
        except queue.Empty:
            return


def wait_ready_device(dm, handle, dm_events, timeout):
    """Poll the process-level snapshot to find a ready device (containing product_no+mac); return the key or None (on timeout).

    Readiness detection follows the design: the snapshot writes `product_no` and `mac` only after the device handshake/info read-back,
    with the same rule as the available devices on the voice page in app.py. Prefer a key that also exists in this handle's session list.
    """
    started = time.monotonic()
    deadline = started + timeout
    last_report = started
    registry = {}
    while time.monotonic() < deadline:
        _drain_discard(dm_events)  # Scan/handshake events are not recorded, avoiding unbounded queue growth
        try:
            registry = dm.get_all_devices_json()
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] get_all_devices_json 失败: {exc}", file=sys.stderr)
            registry = {}
        ready = device_ready_keys(registry)
        if ready:
            print(f"[ready] 设备快照: {json.dumps(registry, ensure_ascii=False)}")
            try:
                sessions = dm.list_devices(handle) or {}
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] list_devices 失败: {exc}", file=sys.stderr)
                sessions = {}
            for key in ready:
                if key in sessions:
                    return key
            return ready[0]
        now = time.monotonic()
        if now - last_report >= 5.0:
            print(f"[ready] 已等待 {now - started:.0f}s，当前快照: "
                  f"{json.dumps(registry, ensure_ascii=False)}")
            last_report = now
        time.sleep(READY_POLL_SECONDS)
    print(f"[ready] 超时未发现就绪设备，最终快照: {json.dumps(registry, ensure_ascii=False)}")
    return None


def pump_dm(events, target_addr, stats, forward_audio=None):
    """Consume the dm event queue: count event codes; count PCM for the target device and forward it to iat."""
    while True:
        try:
            code, addr, raw = events.get_nowait()
        except queue.Empty:
            return
        counts = stats["dm_event_counts"]
        counts[code] = counts.get(code, 0) + 1
        if code != EVENT_PCM_DATA or (target_addr is not None and addr != target_addr):
            continue
        stats["pcm_frames"] += 1
        stats["pcm_bytes"] += len(raw)
        if forward_audio is not None and raw:
            rc = forward_audio(raw)
            if rc != 0:
                stats["put_audio_errors"].append(rc)


def _translate_segment(stats, translator, text, langs):
    seg = len(stats["translations"]) + 1
    try:
        code, payload = translator.translate_mt(text, *langs)
    except Exception as exc:  # noqa: BLE001 binding exceptions are also recorded, so the script does not crash
        stats["translations"].append({"seg": seg, "src": text, "code": None, "text": "",
                                      "error": str(exc)})
        print(f"    [mt] [{seg}] 翻译异常: {exc}")
        return
    translated = join_translation(payload)
    stats["translations"].append({"seg": seg, "src": text, "code": code, "text": translated})
    if code == 0:
        print(f"    [mt] [{seg}] {text} → {translated or '（空译文）'}")
    else:
        print(f"    [mt] [{seg}] 翻译失败 code={code}: {translator.last_error()}")


def pump_voice(events, stats, translator, langs):
    """Consume the voice event queue: count action/status, collect rawText, translate each final segment (translation flow only)."""
    while True:
        try:
            kind, raw = events.get_nowait()
        except queue.Empty:
            return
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
                {"code": msg.get("code"), "data": str(msg.get("data") or raw[:200])})
            continue
        if kind != VOICE_EVENT_RESULT and action != "result":
            continue
        status = msg.get("status")
        stats["result_count"] += 1
        stats["status_counts"][status] = stats["status_counts"].get(status, 0) + 1
        text = str(msg.get("rawText") or "")
        if text:
            stats["raw_texts"].append(text)
            del stats["raw_texts"][:-RAW_TEXT_KEEP]
            if status == 0:
                stats["interim_latest"] = text
        if status == 1:
            if not text:
                stats["empty_finals"] += 1
                continue
            stats["finals"].append(text)
            print(f"    [{stats.get('engine', 'iat')}] final: {text}")
            if translator is not None and stats["translate"]:
                _translate_segment(stats, translator, text, langs)


def _safe_rc(stats, key, label, fn, *fn_args):
    """Fallback for cleanup-type binding calls: exceptions are recorded in `cleanup_errors` and rc is set to None; the summary is not interrupted.

    KeyboardInterrupt is a BaseException and is not caught here (main still exits with 130).
    """
    try:
        stats[key] = fn(*fn_args)
    except Exception as exc:  # noqa: BLE001
        stats[key] = None
        stats["cleanup_errors"].append(f"{label}: {exc}")
        print(f"  [warn] {label} 异常: {exc}", file=sys.stderr)


def converge_verdict(end_rc, stop_rc, cleanup_errors, last_error):
    """Wrap-up verdict → `(converged, note)`; -21 (session already exited naturally) is treated as benign convergence."""
    if end_rc is None:
        return False, f"end 绑定异常: {'; '.join(cleanup_errors)}"
    if end_rc not in (0, -21):
        return False, f"end rc={end_rc}: {last_error}"
    if stop_rc is None:
        return False, f"stop 绑定异常: {'; '.join(cleanup_errors)}"
    if stop_rc in (0, -21):
        detail = "会话已自然退出" if stop_rc == -21 else "已停止"
        return True, f"stop rc={stop_rc}（{detail}）"
    return False, f"stop rc={stop_rc}（超时未退出）: {last_error}"


def run_flow(label, args, dm, handle, voice, translator, addr, translate, dm_events, entry):
    """Record → IAT/AIUI → (optional per-segment MT) → wrap-up; return structured statistics (handles are cleaned up on exception paths too).

    `entry` is a recognition language table entry: iat languages → `{"language","accent"}`, aiui dialects → `{"scene"}`.
    """
    kind, config = voice_engine_config(entry)
    engine_label = f"{kind}({entry['name']})"
    print(f"\n=== 流程 {label}（{'翻译' if translate else '听写'}）@ {addr} ===")
    print(f"  [lang] index={entry['index']} name={entry['name']} engine={engine_label} "
          f"cfg={json.dumps(config, ensure_ascii=False)}")
    langs = (VOICE_TRANSLATE_FROM, VOICE_TRANSLATE_TO)
    voice_events: queue.Queue = queue.Queue()

    def on_voice_event(event_type, json_bytes, _user):
        voice_events.put((event_type, bytes(json_bytes) if json_bytes else b""))

    _drain_discard(dm_events)  # Discard leftover events from the readiness wait/previous flow

    stats = {
        "flow": label, "addr": addr, "translate": translate,
        "engine": kind, "lang_index": entry["index"], "lang_name": entry["name"],
        "record_seconds": args.record_seconds,
        "start_record_rc": None, "start_rc": None, "end_rc": None,
        "stop_record_rc": None, "stop_rc": None, "destroy_rc": None,
        "cleanup_errors": [],
        "pcm_frames": 0, "pcm_bytes": 0, "put_audio_errors": [],
        "dm_event_counts": {}, "voice_event_counts": {}, "voice_actions": {},
        "voice_errors": [], "result_count": 0, "status_counts": {},
        "raw_texts": [], "interim_latest": "", "finals": [], "empty_finals": 0,
        "translations": [], "converged": False, "converged_reason": "未执行收尾",
        "wait_elapsed": 0.0,
    }

    rec = None
    record_active = False
    destroyed = False
    try:
        stats["start_record_rc"] = dm.start_record(handle, addr)
        print(f"  [dm] start_record rc={stats['start_record_rc']}")
        if stats["start_record_rc"] != 0:
            stats["converged_reason"] = (
                f"start_record rc={stats['start_record_rc']}: {dm.last_error()}")
            return stats
        record_active = True

        try:
            rec = voice.create(kind, config, on_voice_event)
        except Exception as exc:  # noqa: BLE001 binding-layer exceptions are faithfully recorded as failures
            stats["start_rc"] = -1
            stats["converged_reason"] = f"{kind} create 异常: {exc}"
            return stats
        stats["start_rc"] = voice.start(kind, rec)
        print(f"  [{engine_label}] create/start rc={stats['start_rc']}")
        if stats["start_rc"] != 0:
            stats["converged_reason"] = (
                f"{kind}_start rc={stats['start_rc']}: {voice.last_error()}")
            return stats

        def forward(frame):
            return voice.put_audio(kind, rec, frame)

        record_deadline = time.monotonic() + args.record_seconds
        while time.monotonic() < record_deadline:
            pump_dm(dm_events, addr, stats, forward)
            pump_voice(voice_events, stats, translator, langs)
            time.sleep(0.005)
        print(f"  [rec] 录制 {args.record_seconds:g}s：PCM {stats['pcm_frames']} 帧 / "
              f"{stats['pcm_bytes']} 字节（期间 result {stats['result_count']} 条）")

        _safe_rc(stats, "stop_record_rc", "stop_record", dm.stop_record, handle, addr)
        record_active = False
        pump_dm(dm_events, addr, stats, forward)  # Feed tail-audio PCM into the engine send queue

        # Audio write complete: wait for the send queue to drain (no end/stop is sent at this stage, so the server will not send the final frame early).
        drain_deadline = time.monotonic() + IAT_STOP_DRAIN_SECONDS
        while time.monotonic() < drain_deadline:
            pump_dm(dm_events, addr, stats, None)  # Recording stopped: late PCM is only counted
            pump_voice(voice_events, stats, translator, langs)
            time.sleep(0.01)
        print(f"  [{engine_label}] stop_record rc={stats['stop_record_rc']}，音频写入完成"
              f"（drain {IAT_STOP_DRAIN_SECONDS:g}s）")

        # Wrap-up aligned with Assistant5 engine_manager.stop(): call stop() [immediately] after END_TAG.
        # stop fires first (sets the stop flag first), the server's final frame arrives afterwards → status=1 (iat_stable)
        # Final result; per-segment translation is produced here. If stop is delayed long after end, the server has already finalized and closed the connection,
        # the final frame is emitted with status=0 (i.e. the app behavior before the fix: recognition works but translation yields no result).
        end_time = time.monotonic()
        _safe_rc(stats, "end_rc", f"{kind} end", voice.end, kind, rec)
        _safe_rc(stats, "stop_rc", f"{kind} stop", voice.stop, kind, rec)  # Not running → -21
        post_deadline = time.monotonic() + IAT_POST_STOP_PUMP_SECONDS
        while time.monotonic() < post_deadline:
            pump_voice(voice_events, stats, translator, langs)
            time.sleep(0.01)
        stats["wait_elapsed"] = time.monotonic() - end_time
        print(f"  [{engine_label}] end rc={stats['end_rc']}, stop rc={stats['stop_rc']}，"
              f"收尾 {stats['wait_elapsed']:.2f}s：result {stats['result_count']} 条"
              f"（interim {stats['status_counts'].get(0, 0)} / final {stats['status_counts'].get(1, 0)}）")

        stats["converged"], stats["converged_reason"] = converge_verdict(
            stats["end_rc"], stats["stop_rc"], stats["cleanup_errors"], voice.last_error())

        _safe_rc(stats, "destroy_rc", f"{kind} destroy", voice.destroy, kind, rec)
        destroyed = stats["destroy_rc"] is not None
        print(f"  [{engine_label}] destroy rc={stats['destroy_rc']}")
        return stats
    finally:
        if record_active:
            try:
                dm.stop_record(handle, addr)
            except Exception as exc:  # noqa: BLE001
                print(f"  [warn] 清理 stop_record 失败: {exc}", file=sys.stderr)
        if rec is not None and not destroyed:
            try:
                voice.stop(kind, rec)  # Ignore -21 when not running
            except Exception as exc:  # noqa: BLE001
                print(f"  [warn] 清理 stop 失败: {exc}", file=sys.stderr)
            try:
                voice.destroy(kind, rec)
            except Exception as exc:  # noqa: BLE001
                print(f"  [warn] 清理 destroy 失败: {exc}", file=sys.stderr)


def flow_gates(stats):
    """Flow criteria → `[(name, passed, note)]`; a put_audio failure adds a separate criterion."""
    errors = stats["voice_errors"]
    prefix = f"flow {stats['flow']} · "
    engine = stats.get("engine", "iat")
    return [
        (prefix + f"{engine}_start rc==0（非 -31/-99）", stats["start_rc"] == 0,
         f"rc={stats['start_rc']}"),
        (prefix + "PCM 帧数 > 0", stats["pcm_frames"] > 0,
         f"{stats['pcm_frames']} 帧 / {stats['pcm_bytes']} 字节"),
        (prefix + "stop/end 在 deadline 内收敛", stats["converged"],
         stats["converged_reason"]),
        (prefix + "无 voice ERROR 事件", not errors,
         f"{len(errors)} 条" + (f"：{errors[:3]}" if errors else "")),
        (prefix + "put_audio 无失败", not stats["put_audio_errors"],
         f"{len(stats['put_audio_errors'])} 次"),
        (prefix + "清理调用无绑定异常", not stats["cleanup_errors"],
         f"{len(stats['cleanup_errors'])} 条"
         + (f"：{stats['cleanup_errors'][:3]}" if stats["cleanup_errors"] else "")),
    ]


def direct_mt_check(translator):
    """Direct MT check; returns `(status, line)`, status ∈ {PASS, SKIP, FAIL}."""
    try:
        code, payload = translator.translate_mt(
            DIRECT_MT_TEXT, VOICE_TRANSLATE_FROM, VOICE_TRANSLATE_TO)
    except Exception as exc:  # noqa: BLE001
        return "FAIL", f"translate_mt 异常: {exc}"
    text = join_translation(payload)
    if code == 0:
        return "PASS", f"code=0 译文={text!r}"
    if code in MT_SKIP_CODES:
        reason = "云端错误 -30" if code == -30 else "鉴权上下文缺失 -31"
        return "SKIP", f"code={code}（{reason}）: {translator.last_error()}"
    return "FAIL", f"code={code}: {translator.last_error()}"


def print_summary(all_stats, gates):
    print("\n=== 汇总 ===")
    for stats in all_stats:
        finals = stats["finals"]
        print(f"[flow {stats['flow']}] 翻译={'on' if stats['translate'] else 'off'} "
              f"engine={stats.get('engine', 'iat')}({stats.get('lang_name', '')}) "
              f"addr={stats['addr']} 录音 {stats['record_seconds']:g}s")
        print(f"  PCM: {stats['pcm_frames']} 帧 / {stats['pcm_bytes']} 字节；"
              f"dm 事件: {_fmt_counts(stats['dm_event_counts'])}")
        print(f"  voice: result={stats['result_count']}"
              f"（status {_fmt_counts(stats['status_counts'])}），"
              f"action: {_fmt_counts(stats['voice_actions'])}，"
              f"errors={len(stats['voice_errors'])}，空 final={stats['empty_finals']}")
        if stats["cleanup_errors"]:
            print(f"  绑定异常: {'; '.join(stats['cleanup_errors'])}")
        print(f"  final 文本 {len(finals)} 条"
              + (f": {' | '.join(finals[:5])}" if finals else "（安静环境可为 0）"))
        if stats["result_count"] == 0 and not stats["translate"]:
            print(f"  [提示] 未取得识别结果，{stats.get('engine', 'iat').upper()}"
                  " 云端路径未正向验证"
                  "（安静环境属预期；建议有语音环境复跑或跑 --flow all 以直接 MT 检查背书）")
        if stats["translate"]:
            if stats["translations"]:
                for item in stats["translations"][:10]:
                    print(f"  译文[{item['seg']}]: code={item['code']} {item['text']!r}")
            else:
                print("  译文: 0 段（本次会话无 status==1 final；直接 MT 检查另行验证管道）")
        if stats["raw_texts"]:
            print(f"  最近 rawText: {' | '.join(stats['raw_texts'][-5:])}")
    print("\n门槛:")
    for name, passed, detail in gates:
        print(f"  [{PASS if passed else FAIL}] {name}：{detail}")
    overall = all(passed for _, passed, _ in gates)
    print(f"\n结论: {'全部门槛通过' if overall else '存在未通过门槛'}"
          f"（退出码 {0 if overall else 1}）")
    return overall


def cleanup(dm, handle):
    if dm is None or handle is None:
        return
    try:
        dm.stop(handle)
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] dm stop 失败: {exc}", file=sys.stderr)
    try:
        dm.destroy(handle)
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] dm destroy 失败: {exc}", file=sys.stderr)


def main(argv=None) -> int:
    args = parse_args(argv)
    print("=== MSpeech UIdemo 语音流程自测（无 UI）===")
    entry = voice_language(args.language)
    if entry is None:
        valid = ", ".join(str(item["index"]) for item in VOICE_LANGUAGES)
        print(f"[FAIL] 未知识别语言 index={args.language}；可选: {valid}")
        return 1
    kind, cfg_preview = voice_engine_config(entry)
    print(f"[lang] index={entry['index']} name={entry['name']} "
          f"engine={kind} cfg={json.dumps(cfg_preview, ensure_ascii=False)}")
    try:
        sdk_dir = locate_sdk_dir()
    except FileNotFoundError as exc:
        print(f"[FAIL] 未找到 SDK 动态库产物: {exc}")
        return 1
    print(f"[sdk] 目录: {sdk_dir}")

    try:
        dm = DeviceManagerLib(sdk_dir)
        voice = VoiceLib(sdk_dir)
        translator = TranslatorLib(sdk_dir) if args.flow in ("b", "all") else None
    except (OSError, AttributeError) as exc:
        print(f"[FAIL] 动态库加载失败: {exc}")
        return 1
    abi = f"[sdk] ABI: dm={dm.abi_version()} voice={voice.abi_version()}"
    if translator is not None:
        abi += f" translator={translator.abi_version()}"
    print(abi)

    dm_events: queue.Queue = queue.Queue()

    def on_dm_event(code, data, size, addr, _user):
        addr_s = addr.decode("utf-8", "replace") if addr else ""
        raw = c.string_at(data, size) if data and size else b""
        dm_events.put((code, addr_s, raw))

    ble = has_ble_library(sdk_dir)
    config = DmConfig(device_names=None, paired_only=1, enable_usb=1,
                      enable_ble=1 if ble else 0, usb_scan_interval_ms=0, flags=1)
    print(f"[dm] BLE 兄弟库: {'内建' if ble else '未包含（USB-only）'}")

    handle = None
    try:
        try:
            handle = dm.create(config, on_dm_event)
        except RuntimeError as exc:
            print(f"[FAIL] dm create 失败: {exc}")
            return 1
        rc = dm.start(handle)
        if rc != 0:
            print(f"[FAIL] dm start rc={rc}: {dm.last_error()}")
            return 1
        print("[dm] start 成功，等待就绪设备…")

        addr = wait_ready_device(dm, handle, dm_events, args.ready_timeout)
        if addr is None:
            print(f"[FAIL] 未发现就绪设备：快照无 product_no+mac（等待 {args.ready_timeout:g}s）")
            print("[FAIL] 请连接已配对接收器/USB 设备后重试；本脚本不伪造通过。")
            print("\n门槛:")
            print(f"  [{FAIL}] 找到就绪设备（快照含 product_no+mac）："
                  f"超时 {args.ready_timeout:g}s")
            print("\n结论: 存在未通过门槛（退出码 1）")
            return 1
        print(f"[ready] 就绪设备: {addr}")

        flows = []
        if args.flow in ("a", "all"):
            flows.append(("a", False))
        if args.flow in ("b", "all"):
            flows.append(("b", True))

        all_stats = []
        gates = []
        for label, translate in flows:
            stats = run_flow(label, args, dm, handle, voice, translator, addr,
                             translate, dm_events, entry)
            all_stats.append(stats)
            gates.extend(flow_gates(stats))

        if translator is not None:
            mt_status, mt_line = direct_mt_check(translator)
            if mt_status == "SKIP":
                print(f"\n[SKIP] 翻译管道：{mt_line}")
            else:
                print(f"\n[mt] 直接检查 {DIRECT_MT_TEXT!r} auto→en: {mt_line}")
            gate_pass = mt_status == "PASS"
            detail = mt_line if mt_status == "PASS" else f"{mt_status}：{mt_line}"
            gates.append((f"直接 MT 检查（{DIRECT_MT_TEXT}→en）", gate_pass, detail))

        print_summary(all_stats, gates)
        return 0 if all(passed for _, passed, _ in gates) else 1
    except KeyboardInterrupt:
        print("\n[中断] Ctrl+C，正在清理会话与设备管理器…")
        return 130
    finally:
        cleanup(dm, handle)


if __name__ == "__main__":
    raise SystemExit(main())
