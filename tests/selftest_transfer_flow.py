#!/usr/bin/env python3
# -*- encoding: utf-8 -*-
"""Quick transfer (mspeech-transfer) self-test: wired offline full-chain gate / wifi real-device manual.

Usage:
  python tests/selftest_transfer_flow.py --mode wired
  python tests/selftest_transfer_flow.py --mode wired --source DIR
  python tests/selftest_transfer_flow.py --mode wifi --addr <device-key>

wired (offline, no device/network; executed for real through the dylib `libmspeech_transfer.*`):
  1. MD-REC source directory (by default copies the repo-committed `fixtures/transfer/CALL_fixture.opus` into
     `RECORDS/` of a temp directory; for `--source DIR`, DIR is the MD-REC mount root and must contain
     `RECORDS/`) → temp download directory: WAV generated, local opus deleted in the download directory, source directory preserved,
     `metadata.json` written (fixture mode additionally asserts duration ≈1s, data chunk 32000B);
  2. Second run on the same directory: zero increment (no file events, completed synced==total and total
     matches the first run);
  3. Empty RECORDS: completed total==0 (an empty directory does not error; the hint is shown on the status line);
  4. Missing RECORDS: worker fails with INVALID_SOURCE(-13) (files outside RECORDS must not be scanned).

wifi (real-device manual; requires the device to be present; this library has no audio interface and triggers no extra system authorization): enable the device FTP
hotspot (dm `set_ftp_transfer`) → wait for the device 0x9C ready notification (forwarded by the script) → connect to the device
hotspot (networksetup/osascript primary path, prompts for admin authorization when WiFi is off; CoreWLAN optional
best-effort, gated by location services) → FTP download/decode/record → automatically disconnect the hotspot; before and after script execution
prints step-by-step instructions and a manual confirmation checklist; hotspot shutdown/network restoration can only be verified manually (no fabricated automatic assertions).

Exit codes: 0 if all gates pass; otherwise 1 (Ctrl+C 130).
"""
from __future__ import annotations

import argparse
import ctypes as c
import json
import pathlib
import queue
import shutil
import sys
import tempfile
import time
import wave

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from constants import ACTION_SET_FTP_TRANSFER, console_marks
from sdk_loader import (
    DeviceManagerLib,
    DmConfig,
    TransferLib,
    has_ble_library,
    locate_sdk_dir,
)
from selftest_voice_flow import cleanup

PASS, FAIL = console_marks()

MODE_WIRED = "wired"
MODE_WIFI = "wifi"

FIXTURE_DIR = pathlib.Path(__file__).resolve().parent / "fixtures" / "transfer"
FIXTURE_NAME = "CALL_fixture.opus"
FIXTURE_PACKETS = 50
FIXTURE_SAMPLES = FIXTURE_PACKETS * 320
FIXTURE_DATA_BYTES = FIXTURE_SAMPLES * 2       # 16000 samples × 2B (excluding 44B WAV header)
FIXTURE_DURATION = FIXTURE_SAMPLES / 16000.0   # 1.0s
DURATION_TOLERANCE = 0.05

WIRED_METADATA_KEY = "wired"   # Wired task metadata key (engine::WIRED_METADATA_KEY)
CANCEL_GRACE_SECONDS = 5.0     # Grace period to wait for cancellation convergence after timeout

ERROR_CLASSES = {
    -12: "TIMEOUT（等待超时）",
    -13: "PARAM（参数/配置非法）",
    -20: "HANDLE（句柄非法）",
    -21: "NOT_STARTED（未运行）",
    -25: "BUFFER（输出缓冲不足）",
    -26: "UNSUPPORTED（平台不支持）",
    -28: "BUSY（已有任务运行中）",
    -30: "SYSTEM（网络/FTP/解码失败）",
    -33: "PERMISSION（权限/热点连接失败）",
    -99: "UNKNOWN（未知错误）",
}

WIFI_STEPS = """\
手册步骤：
  1. 确认设备已通过 USB 连接并完成握手/鉴权；--addr 即 dm 会话 key
     （UIdemo 设备页「会话 key：…」或形如 4#aabbccddeeff）；
  2. 保持 WiFi 开启：关联热点主路径为 networksetup/osascript；WiFi 关闭时
     会弹系统管理员授权对话框（拒绝 → -33，不重试）；
  3. （可选）启用「定位服务」可让 CoreWLAN 优先路径生效；networksetup
     主路径不需要定位权限（本库无音频接口、不触发额外系统授权）；
  4. 确认本机不在 192.168.0.x 网段（设备 FTP 固定 192.168.0.1，网段冲突会
     连到错误主机）；
  5. 运行期间本机 WiFi 会临时切换到设备热点（SSID 来自设备 WiFi 凭证），
     传输完成后库端 best-effort 断开热点并恢复系统自动回连。

执行后人工确认（脚本无法自动断言）：
  [ ] 菜单栏 WiFi 已回到原网络（或处于系统自动回连中）；
  [ ] 设备热点已关闭（设备侧指示灯/助手 App 状态）；
  [ ] 下载目录含 WAV 与 metadata.json（无录音时 total=0 亦为正常）。"""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="UIdemo 快传自测（wired 离线全链路 / wifi 真机手册，无 UI）")
    parser.add_argument("--mode", choices=(MODE_WIRED, MODE_WIFI), default=MODE_WIRED,
                        help="wired=离线直拷（默认）；wifi=真机热点回传")
    parser.add_argument("--source", default=None,
                        help="wired 源目录（默认复制仓库 fixture 到临时目录）")
    parser.add_argument("--fixture", action="store_true",
                        help="显式使用仓库 fixture（默认行为；与 --source 互斥）")
    parser.add_argument("--addr", default=None,
                        help="wifi 设备会话 key（dm list_devices 的 key）")
    parser.add_argument("--timeout", type=float, default=120.0,
                        help="单次传输等待终局上限秒（默认 120；wifi 建议 ≥300）")
    parser.add_argument("--ready-timeout", type=float, default=30.0,
                        help="wifi 等待设备出现在 dm 列表上限秒（默认 30）")
    parser.add_argument("--sdk-dir", type=pathlib.Path, default=None,
                        help="SDK 动态库目录（默认自动定位 sdk）")
    return parser.parse_args(argv)


def classify(rc) -> str:
    """Error code → failure reason classification (unknown codes are output as-is)."""
    return ERROR_CLASSES.get(rc, f"rc={rc}")


def fixture_path() -> pathlib.Path:
    """The opus fixture bundled with the repository (`fixtures/transfer/CALL_fixture.opus`)."""
    return FIXTURE_DIR / FIXTURE_NAME


def records_dir(source) -> pathlib.Path:
    """The RECORDS recording directory under the MD-REC mount root (wired only scans this subdirectory)."""
    return pathlib.Path(source) / "RECORDS"


def validate_args(args, platform=None) -> str | None:
    """Argument validity; returns the reason when invalid (main exits 1 with [FAIL], not argparse's exit 2)."""
    _ = platform
    if args.source and args.fixture:
        return "--source 与 --fixture 互斥（默认即 fixture）"
    if args.timeout <= 0:
        return f"非法 --timeout={args.timeout:g}（需 > 0）"
    if args.ready_timeout <= 0:
        return f"非法 --ready-timeout={args.ready_timeout:g}（需 > 0）"
    if args.mode == MODE_WIRED:
        if args.source:
            source = pathlib.Path(args.source).expanduser()
            if not source.is_dir():
                return f"--source 目录不存在: {source}"
            records = records_dir(source)
            if not records.is_dir():
                return f"--source 缺少 RECORDS 目录: {records}"
            if not any(records.rglob("*.opus")):
                return f"--source/RECORDS 目录不含 .opus 文件: {records}"
        elif not fixture_path().is_file():
            return f"仓库 fixture 缺失: {fixture_path()}（应随仓库提交）"
    else:
        if not str(args.addr or "").strip():
            return "wifi 模式必须提供 --addr（设备会话 key，形如 4#aabbccddeeff）"
    return None


def opus_to_wav_name(name) -> str:
    """`xxx.opus → xxx.wav` (file_stem + .wav, aligned with sync.rs)."""
    return pathlib.Path(str(name)).stem + ".wav"


def wav_info(path):
    """WAV → `(data chunk byte count, duration in seconds)`; non-WAV/corrupt raises `(OSError, wave.Error)`."""
    with wave.open(str(path), "rb") as wav:
        data_bytes = wav.getnframes() * wav.getnchannels() * wav.getsampwidth()
        duration = wav.getnframes() / float(wav.getframerate())
    return data_bytes, duration


def wav_duration_seconds(path) -> float:
    """WAV data chunk duration (seconds)."""
    return wav_info(path)[1]


def metadata_records(download_dir, key, wav_name) -> bool:
    """Whether `devices[key].files[wav_name]` exists in `metadata.json` (False on read failure)."""
    try:
        payload = json.loads(
            (pathlib.Path(download_dir) / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    files = ((payload.get("devices") or {}).get(key) or {}).get("files") or {}
    return wav_name in files


def zero_increment(completed, file_events, expected_total=None) -> bool:
    """Second-run zero-increment check: no file events, completed.synced == completed.total,
    and (when `expected_total` is given) total matches the first run (locking in the same number of files scanned)."""
    if file_events or not isinstance(completed, dict):
        return False
    synced, total = completed.get("synced"), completed.get("total")
    if not (isinstance(synced, int) and isinstance(total, int) and synced == total):
        return False
    return expected_total is None or total == expected_total


def count_opus(root) -> int:
    """Recursively count `.opus` files (case-insensitive)."""
    return sum(1 for path in pathlib.Path(root).rglob("*")
               if path.is_file() and path.name.lower().endswith(".opus"))


def prepare_source(args, tmp_root):
    """Build the wired source directory: use `--source` as-is; otherwise copy the repo fixture to a temp directory.

    The source directory is the MD-REC mount root; the fixture is placed in its RECORDS subdirectory.
    Returns `(source_dir, using_fixture)`; raises RuntimeError if the fixture is missing.
    """
    if args.source:
        return pathlib.Path(args.source).expanduser(), False
    source = tmp_root / "wired_source"
    records = records_dir(source)
    records.mkdir(parents=True, exist_ok=True)
    fixture = fixture_path()
    if not fixture.is_file():
        raise RuntimeError(f"fixture 缺失: {fixture}（应随仓库提交）")
    shutil.copyfile(fixture, records / fixture.name)
    return source, True


def run_transfer(lib, config, timeout, dm_handle=None, action_state=None):
    """Run one transfer through the dylib and collect events until `done` (or timeout + cancellation convergence).

    Returns a dict: start_rc / start_error / events / file_events / error_events /
    completed / terminal / timeout / destroy_rc / cleanup_errors.
    `action_state` (optional dict): written during the run as `{"handle","running"}`, for the host dm
    callback to forward `ACTION_SET_FTP_TRANSFER` (the engine wakes the hotspot-ready wait).
    """
    events: queue.Queue = queue.Queue()

    def on_event(json_bytes, _user):
        raw = json_bytes if isinstance(json_bytes, bytes) else (
            c.string_at(json_bytes) if json_bytes else b"")
        try:
            event = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            event = {"event": "raw",
                     "text": raw.decode("utf-8", "replace") if raw else ""}
        events.put(event)

    result = {"start_rc": None, "start_error": "", "events": [],
              "file_events": [], "error_events": [], "completed": None,
              "terminal": None, "timeout": False, "destroy_rc": None,
              "cleanup_errors": []}

    def _collect(event):
        result["events"].append(event)
        kind = event.get("event")
        if kind == "file":
            result["file_events"].append(event)
        elif kind == "error":
            result["error_events"].append(event)
        elif kind == "completed":
            result["completed"] = event
        elif kind == "state" and event.get("status") == "done":
            result["terminal"] = "done"

    handle = lib.create(on_event, dm_handle=dm_handle)
    if action_state is not None:
        action_state["handle"] = handle
        action_state["running"] = True
    try:
        result["start_rc"] = lib.start(handle, config)
        if result["start_rc"] != 0:
            result["start_error"] = lib.last_error()
            return result
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and result["terminal"] is None:
            try:
                _collect(events.get(timeout=0.2))
            except queue.Empty:
                continue
        if result["terminal"] is None:
            result["timeout"] = True
            if lib.cancel(handle) == 0:
                tail = time.monotonic() + CANCEL_GRACE_SECONDS
                while time.monotonic() < tail and result["terminal"] is None:
                    try:
                        _collect(events.get(timeout=0.2))
                    except queue.Empty:
                        continue
    except Exception as exc:  # noqa: BLE001 bind the exception and record the failure truthfully
        result["cleanup_errors"].append(f"run: {exc}")
    finally:
        if action_state is not None:
            action_state["running"] = False
            action_state["handle"] = None
        try:
            result["destroy_rc"] = lib.destroy(handle)
        except Exception as exc:  # noqa: BLE001
            result["cleanup_errors"].append(f"destroy: {exc}")
    return result


def wired_gates(stats):
    """wired gates → `[(name, passed, description)]`."""
    run1 = stats["run1"]
    run2 = stats["run2"]
    empty = stats["empty"]

    run1_ok = (run1.get("start_rc") == 0 and run1.get("terminal") == "done"
               and not run1.get("timeout"))
    gates = [("run1 启动且终局完成", run1_ok,
              f"start_rc={run1.get('start_rc')} terminal={run1.get('terminal')} "
              f"timeout={run1.get('timeout')}"
              + (f" start_error={run1.get('start_error')}" if run1.get("start_error") else ""))]

    completed1 = run1.get("completed") or {}
    file_events = run1.get("file_events") or []
    files_ok = (run1_ok and completed1.get("total", 0) >= 1
                and completed1.get("synced") == completed1.get("total")
                and all(event.get("ok") for event in file_events))
    gates.append(("run1 文件全部成功",
                  files_ok,
                  f"synced={completed1.get('synced')}/{completed1.get('total')} "
                  f"files={len(file_events)} errors={len(run1.get('error_events') or [])}"))

    wav_names = [opus_to_wav_name(event.get("name")) for event in file_events]
    wav_details, wav_ok = [], True
    for name in wav_names:
        path = pathlib.Path(stats["download_dir"]) / name
        if not path.is_file():
            wav_ok = False
            wav_details.append(f"{name}: 缺失")
            continue
        try:
            data_bytes, duration = wav_info(path)
        except (OSError, wave.Error) as exc:
            wav_ok = False
            wav_details.append(f"{name}: {exc}")
            continue
        wav_details.append(f"{name}: {data_bytes}B {duration:.3f}s")
        if stats["using_fixture"] and (
            data_bytes != FIXTURE_DATA_BYTES
            or abs(duration - FIXTURE_DURATION) > DURATION_TOLERANCE
        ):
            wav_ok = False
            wav_details.append(
                f"（fixture 期望数据段 {FIXTURE_DATA_BYTES}B ≈{FIXTURE_DURATION:.1f}s）")
    gates.append(("WAV 生成（fixture 断言 32000B/≈1s）", wav_ok and bool(wav_names),
                  "；".join(wav_details) or "无文件事件"))

    leftovers = sorted(path.name for path in pathlib.Path(stats["download_dir"]).glob("*.opus"))
    gates.append(("下载目录本地 opus 已删除", not leftovers,
                  f"残留: {leftovers}" if leftovers else "无残留"))

    records = records_dir(stats["source"])
    source_ok = (count_opus(records) == stats["source_opus_count"]
                 and (not stats["using_fixture"]
                      or (records / FIXTURE_NAME).is_file()))
    gates.append(("源目录未被改动（只读）", source_ok,
                  f"RECORDS opus 数 {count_opus(records)}"
                  f" == 初始 {stats['source_opus_count']}"))

    metadata_ok = bool(wav_names) and all(
        metadata_records(stats["download_dir"], WIRED_METADATA_KEY, name)
        for name in wav_names)
    gates.append(("metadata.json 已记录", metadata_ok,
                  f"key={WIRED_METADATA_KEY} files={len(wav_names)}"))

    expected_total = (completed1.get("total")
                      if isinstance(completed1.get("total"), int) else None)
    run2_ok = (run2.get("start_rc") == 0 and run2.get("terminal") == "done"
               and zero_increment(run2.get("completed"), run2.get("file_events"),
                                  expected_total))
    gates.append(("二次运行零增量（total 与首次一致）", run2_ok,
                  f"synced={(run2.get('completed') or {}).get('synced')}"
                  f"/{(run2.get('completed') or {}).get('total')}"
                  f"（首次 {expected_total}）"
                  f" files={len(run2.get('file_events') or [])}"))

    empty_completed = empty.get("completed") or {}
    empty_ok = (empty.get("start_rc") == 0 and empty.get("terminal") == "done"
                and not empty.get("error_events")
                and empty_completed.get("total") == 0)
    gates.append(("空源目录 completed total==0", empty_ok,
                  f"total={empty_completed.get('total')} "
                  f"synced={empty_completed.get('synced')} "
                  f"errors={len(empty.get('error_events') or [])}"))

    missing = stats["missing_records"]
    missing_errors = missing.get("error_events") or []
    missing_ok = (
        missing.get("start_rc") == 0
        and missing.get("terminal") == "done"
        and any(event.get("code") == -13
                and event.get("error_code") == "INVALID_SOURCE"
                for event in missing_errors)
    )
    gates.append(("缺少 RECORDS 返回 INVALID_SOURCE(-13)", missing_ok,
                  f"errors={missing_errors}"))

    cleanup_errors = (stats.get("cleanup_errors") or [])
    destroy_results = [run.get("destroy_rc")
                       for run in (run1, run2, empty, missing)]
    cleanup_ok = not cleanup_errors and all(rc == 0 for rc in destroy_results)
    gates.append(("清理调用无绑定异常且 destroy rc==0", cleanup_ok,
                  f"绑定异常 {len(cleanup_errors)} 条、destroy_rc={destroy_results}"
                  + (f"：{cleanup_errors[:3]}" if cleanup_errors else "")))
    return gates


def run_wired(args, sdk_dir) -> int:
    """wired offline full chain: four transfers + gate summary."""
    transfer = TransferLib(sdk_dir)
    print(f"[sdk] transfer 目录: {sdk_dir} ABI v{transfer.abi_version()}")
    with tempfile.TemporaryDirectory(prefix="mspeech_transfer_selftest_") as tmp:
        tmp_root = pathlib.Path(tmp)
        try:
            source, using_fixture = prepare_source(args, tmp_root)
        except RuntimeError as exc:
            print(f"[FAIL] {exc}")
            return 1
        records = records_dir(source)
        download_dir = tmp_root / "download"
        print(f"[src] 源目录: {source}（fixture={using_fixture}，"
              f"RECORDS opus 数={count_opus(records)}）")
        print(f"[dst] 下载目录: {download_dir}")

        stats = {"mode": MODE_WIRED, "source": str(source),
                 "using_fixture": using_fixture,
                 "download_dir": str(download_dir),
                 "source_opus_count": count_opus(records),
                 "cleanup_errors": []}

        print("\n=== [1/4] fixture/source → WAV + metadata ===")
        stats["run1"] = run_transfer(
            transfer,
            {"mode": MODE_WIRED, "source_path": str(source),
             "download_dir": str(download_dir)},
            args.timeout)
        _print_run(stats["run1"])

        print("\n=== [2/4] 同一目录二次运行（零增量）===")
        stats["run2"] = run_transfer(
            transfer,
            {"mode": MODE_WIRED, "source_path": str(source),
             "download_dir": str(download_dir)},
            args.timeout)
        _print_run(stats["run2"])

        print("\n=== [3/4] 空 RECORDS（completed total==0）===")
        empty_source = tmp_root / "empty_source"
        records_dir(empty_source).mkdir(parents=True)
        stats["empty"] = run_transfer(
            transfer,
            {"mode": MODE_WIRED, "source_path": str(empty_source),
             "download_dir": str(tmp_root / "empty_download")},
            args.timeout)
        _print_run(stats["empty"])

        print("\n=== [4/4] 缺少 RECORDS（必须 INVALID_SOURCE）===")
        missing_source = tmp_root / "missing_records_source"
        missing_source.mkdir()
        stats["missing_records"] = run_transfer(
            transfer,
            {"mode": MODE_WIRED, "source_path": str(missing_source),
             "download_dir": str(tmp_root / "missing_download")},
            args.timeout)
        _print_run(stats["missing_records"])

        stats["cleanup_errors"] = (stats["run1"]["cleanup_errors"]
                                   + stats["run2"]["cleanup_errors"]
                                   + stats["empty"]["cleanup_errors"]
                                   + stats["missing_records"]["cleanup_errors"])
        gates = wired_gates(stats)
        return 0 if _print_summary(stats, gates) else 1


def _print_run(run):
    """Print a single-run summary (status line converted: terminal/timeout/error)."""
    print(f"  start_rc={run.get('start_rc')} terminal={run.get('terminal')} "
          f"timeout={run.get('timeout')} destroy_rc={run.get('destroy_rc')}")
    for event in run.get("events") or []:
        if event.get("event") == "state":
            print(f"  [state] {event.get('status')} {event.get('progress')}% "
                  f"{event.get('message')}")
        elif event.get("event") == "file":
            print(f"  [file] {'ok' if event.get('ok') else 'fail'} "
                  f"{event.get('name')} ({event.get('index')}/{event.get('total')})"
                  + (f" {event.get('error')}" if event.get("error") else ""))
        elif event.get("event") == "error":
            print(f"  [error] rc={event.get('code')}"
                  f"（{classify(event.get('code'))}） {event.get('detail')}")
        elif event.get("event") == "completed":
            print(f"  [completed] synced={event.get('synced')}/{event.get('total')} "
                  f"failed={event.get('failed')}")
    for event in run.get("error_events") or []:
        print(f"  !! {event.get('error_code')} {event.get('detail')}")


def wait_for_addr(dm, handle, addr, timeout) -> bool:
    """Wait for `addr` to appear in the dm device snapshot (wifi mode precondition check)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            devices = dm.list_devices(handle) or {}
        except Exception:  # noqa: BLE001
            devices = {}
        if addr in devices:
            return True
        time.sleep(0.5)
    return False


def wifi_gates(stats):
    """wifi gates → `[(name, passed, description)]` (final network restoration must be checked manually)."""
    completed = stats.get("completed") or {}
    metadata_ok = True
    detail = "无录音文件（total=0），无 metadata"
    if completed.get("total"):
        wav_names = [opus_to_wav_name(event.get("name"))
                     for event in stats.get("file_events") or []]
        metadata_ok = bool(wav_names) and all(
            metadata_records(stats["download_dir"], stats["addr"], name)
            for name in wav_names)
        detail = f"files={len(wav_names)}"
    return [
        ("dm 创建/启动且设备就绪", stats.get("dm_ok") is True,
         f"addr={stats.get('addr')}"),
        ("start rc==0", stats.get("start_rc") == 0,
         f"start_rc={stats.get('start_rc')} {stats.get('start_error') or ''}".strip()),
        ("completed 终局到达（无阶段错误）",
         stats.get("terminal") == "done" and bool(stats.get("error_events")) is False,
         f"synced={completed.get('synced')}/{completed.get('total')} "
         f"errors={len(stats.get('error_events') or [])}"),
        ("下载记录（有文件时 metadata）", metadata_ok, detail),
        ("清理调用无绑定异常且 destroy rc==0",
         not stats.get("cleanup_errors") and stats.get("destroy_rc") == 0,
         f"绑定异常 {len(stats.get('cleanup_errors') or [])} 条、"
         f"destroy_rc={stats.get('destroy_rc')}"),
    ]


def run_wifi(args, sdk_dir) -> int:
    """wifi real-device manual: print instructions + execute for real + gates; network restoration checked manually."""
    print("=== wifi 真机模式：分步指引 ===")
    print(WIFI_STEPS)
    print()
    dm = DeviceManagerLib(sdk_dir)
    transfer = TransferLib(sdk_dir)
    print(f"[sdk] 目录: {sdk_dir}（dm ABI v{dm.abi_version()} / "
          f"transfer ABI v{transfer.abi_version()}）")
    dm_events: queue.Queue = queue.Queue()
    action_state = {"handle": None, "running": False}

    def on_dm_event(code, data, size, addr, _user):
        addr_s = addr.decode("utf-8", "replace") if addr else ""
        raw = c.string_at(data, size) if data and size else b""
        dm_events.put((code, addr_s, raw))
        if (code == ACTION_SET_FTP_TRANSFER and action_state["running"]
                and action_state["handle"] is not None):
            value = int.from_bytes(raw[:8], "little", signed=True) if len(raw) >= 8 else -1
            try:
                transfer.notify_device_action(action_state["handle"], addr_s, code, value)
            except Exception as exc:  # noqa: BLE001 callback thread must not throw
                print(f"[warn] notify_device_action: {exc}")

    ble = has_ble_library(sdk_dir)
    config = DmConfig(device_names=None, paired_only=1, enable_usb=1,
                      enable_ble=1 if ble else 0, usb_scan_interval_ms=0, flags=1)
    stats = {"mode": MODE_WIFI, "addr": args.addr, "dm_ok": False,
             "cleanup_errors": []}
    dm_handle = None
    with tempfile.TemporaryDirectory(prefix="mspeech_transfer_wifi_") as tmp:
        download_dir = pathlib.Path(tmp) / "download"
        stats["download_dir"] = str(download_dir)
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
            print(f"[dm] start 成功，等待设备 {args.addr} 就绪…")
            stats["dm_ok"] = wait_for_addr(dm, dm_handle, args.addr, args.ready_timeout)
            if not stats["dm_ok"]:
                print(f"[FAIL] 设备 {args.addr} 未在 {args.ready_timeout:g}s 内出现在列表")
                return 1
            print(f"[ready] 设备就绪: {args.addr}")
            run = run_transfer(
                transfer,
                {"mode": MODE_WIFI, "addr": args.addr,
                 "download_dir": str(download_dir)},
                args.timeout, dm_handle=dm_handle, action_state=action_state)
            _print_run(run)
            stats.update({
                "start_rc": run.get("start_rc"),
                "start_error": run.get("start_error"),
                "terminal": run.get("terminal"),
                "timeout": run.get("timeout"),
                "completed": run.get("completed"),
                "file_events": run.get("file_events"),
                "error_events": run.get("error_events"),
                "destroy_rc": run.get("destroy_rc"),
                "cleanup_errors": run.get("cleanup_errors") or [],
            })
            for event in run.get("error_events") or []:
                if event.get("code") == -33:
                    print(f"[hint] -33 权限/热点类失败：{event.get('detail')}")
        finally:
            cleanup(dm, dm_handle)
            while True:
                try:
                    dm_events.get_nowait()
                except queue.Empty:
                    break
    gates = wifi_gates(stats)
    overall = _print_summary(stats, gates)
    print("\n[MANUAL] 请人工确认：WiFi 已恢复原网络、设备热点已关闭（见上方清单）。")
    return 0 if overall else 1


def _print_summary(stats, gates) -> bool:
    print("\n=== 汇总 ===")
    print(f"模式: {stats.get('mode')}")
    if stats.get("mode") == MODE_WIFI:
        print(f"设备: {stats.get('addr')}；下载目录: {stats.get('download_dir')}")
    else:
        print(f"源目录: {stats.get('source')}；下载目录: {stats.get('download_dir')}")
    print("\n门槛:")
    for name, passed, detail in gates:
        print(f"  [{PASS if passed else FAIL}] {name}：{detail}")
    overall = bool(gates) and all(passed for _, passed, _ in gates)
    print(f"\n结论: {'全部门槛通过' if overall else '存在未通过门槛'}"
          f"（退出码 {0 if overall else 1}）")
    return overall


def main(argv=None) -> int:
    args = parse_args(argv)
    print("=== MSpeech UIdemo 快传自测（mspeech-transfer）===")
    invalid = validate_args(args)
    if invalid:
        print(f"[FAIL] {invalid}")
        return 1
    try:
        sdk_dir = pathlib.Path(args.sdk_dir) if args.sdk_dir else locate_sdk_dir()
    except FileNotFoundError as exc:
        print(f"[FAIL] 未找到 SDK 动态库产物: {exc}")
        return 1
    try:
        if args.mode == MODE_WIRED:
            return run_wired(args, sdk_dir)
        return run_wifi(args, sdk_dir)
    except KeyboardInterrupt:
        print("\n[中断] Ctrl+C，正在清理…")
        return 130
    except (OSError, AttributeError) as exc:
        print(f"[FAIL] 动态库加载/调用失败: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
