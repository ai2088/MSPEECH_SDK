#!/usr/bin/env python3
# -*- encoding: utf-8 -*-
"""OCR page on-device self-test: run a single image through the four flows general/translate/table/document in sequence (no UI).

Usage:
  python tests/selftest_ocr_flow.py --image PATH
  python tests/selftest_ocr_flow.py --from-screen   # self-test after a macOS full-screen screenshot

Optional parameters: `--ready-timeout 30` (max seconds to wait for device readiness), `--document-timeout 120`
(max seconds for the document flow to wait for COMPLETE/ERROR), `--sdk-dir PATH` (SDK artifact directory, auto-located by default).

Prerequisites: the mspeech_sdk artifacts contain `libmspeech_ocr.*` (plus sibling device-layer libraries); the auth context serial_no for the general/translate/document
flows comes from the device-manager process-level device table — when no device is ready, these three
flows are rejected with -31 (the script classifies output by failure reason and does not fake a pass); the table flow requires no device auth,
and still runs and may pass without a device. The real cloud is reachable.

Steps (each flow has an independent gate):
  1. General OCR: general → text non-empty;
  2. Translation: translate (t_from=auto, t_to=cn) → items ≥ 1;
  3. Table: table → cells or excel_base64 non-empty, decode and write
     `tests/logs/ocr_selftest_<ts>.xlsx` and read back for validation;
  4. Document: document_create/start → PAGE/COMPLETE events → pages ≥ 1.

Exit code: 0 if all gates pass; otherwise 1 (Ctrl+C 130). The script also writes a summary record
`tests/logs/ocr_selftest_<ts>.txt` (keeps the most recent 5; the Demo pruning glob only matches
`ocr_table_[0-9]*.xlsx`, so self-test records are not deleted by mistake).
"""
from __future__ import annotations

import argparse
import ctypes as c
import json
import pathlib
import queue
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from constants import (
    OCR_EVENT_COMPLETE,
    OCR_EVENT_ERROR,
    OCR_EVENT_PAGE,
    OCR_IMAGE_SUFFIXES,
    OCR_TRANSLATE_TARGETS,
    VOICE_SEEK_READY_SECONDS,
    console_marks,
    ocr_excel_bytes,
)
from sdk_loader import (
    DeviceManagerLib,
    DmConfig,
    OcrLib,
    has_ble_library,
    locate_sdk_dir,
)
from selftest_voice_flow import (
    _drain_discard,
    _fmt_counts,
    cleanup,
    wait_ready_device,
)

PASS, FAIL = console_marks()

EXPORT_KEEP = 5  # Number of self-test records (txt/xlsx/screenshots) to keep

ERROR_CLASSES = {
    -12: "TIMEOUT（请求/等待超时）",
    -13: "PARAM（参数/请求非法）",
    -20: "HANDLE（句柄非法）",
    -21: "NOT_STARTED（未运行/已取消）",
    -25: "BUFFER（输出缓冲不足）",
    -28: "BUSY（同句柄会话运行中）",
    -29: "AUTH（云端鉴权拒绝）",
    -30: "NETWORK（云端不可达/失败）",
    -31: "DEVICE（鉴权上下文缺失：无就绪设备或 dm 库缺失）",
    -99: "UNKNOWN（未知错误）",
}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="UIdemo OCR 真机自测（单图四链路，无 UI）")
    parser.add_argument("--image", default=None,
                        help="待识别图片路径（与 --from-screen 二选一）")
    parser.add_argument("--from-screen", action="store_true",
                        help="macOS 全屏截图（screencapture -x）后自测")
    parser.add_argument("--ready-timeout", type=float,
                        default=float(VOICE_SEEK_READY_SECONDS),
                        help=f"等待设备就绪上限秒（默认 {VOICE_SEEK_READY_SECONDS}）")
    parser.add_argument("--document-timeout", type=float, default=120.0,
                        help="文档链路等待 COMPLETE/ERROR 上限秒（默认 120）")
    parser.add_argument("--sdk-dir", type=pathlib.Path, default=None,
                        help="SDK 动态库目录（默认自动定位 sdk）")
    return parser.parse_args(argv)


def validate_args(args, platform=None) -> str | None:
    """Parameter validity; returns the reason when invalid (main exits 1 with [FAIL], not argparse's exit 2)."""
    platform = sys.platform if platform is None else platform
    if bool(args.image) == bool(args.from_screen):
        return "必须且只能指定 --image PATH 或 --from-screen 之一"
    if args.from_screen and platform != "darwin":
        return "仅 macOS 支持 --from-screen（screencapture）"
    if args.image:
        path = pathlib.Path(args.image)
        if not path.is_file():
            return f"--image 文件不存在: {path}"
        if path.suffix.lower() not in OCR_IMAGE_SUFFIXES:
            return f"--image 后缀不在支持范围: {path.suffix or '（无）'}"
    if args.document_timeout <= 0:
        return f"非法 --document-timeout={args.document_timeout:g}（需 > 0）"
    return None


def classify(rc) -> str:
    """Error code → failure reason classification (unknown codes are output as-is)."""
    return ERROR_CLASSES.get(rc, f"rc={rc}")


def _stamp() -> str:
    return (f"{time.strftime('%Y%m%d_%H%M%S')}"
            f"_{int(time.time() * 1000) % 1000:03d}")


def prune_selftest_files(directory: pathlib.Path, keep: int = EXPORT_KEEP) -> None:
    """Keep the most recent `keep` `ocr_selftest_*` files (delete the oldest by mtime); fail silently."""
    try:
        files = sorted(directory.glob("ocr_selftest_*"),
                       key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for stale in (files[:-keep] if keep > 0 else files):
        try:
            stale.unlink()
        except OSError:
            pass


def write_table_export(excel_base64, out_dir: pathlib.Path):
    """Decode excel_base64, write `ocr_selftest_<ts>.xlsx`, then read back for validation.

    Returns `(path, bytes_len, error)`; empty input `(None, 0, None)`; on decode/write/read-back
    failure, error is non-empty (the gate uses this to judge failure).
    """
    if not excel_base64:
        return None, 0, None
    try:
        data = ocr_excel_bytes(excel_base64)
    except ValueError as exc:
        return None, 0, f"base64 解码失败: {exc}"
    path = out_dir / f"ocr_selftest_{_stamp()}.xlsx"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if path.stat().st_size != len(data) or path.read_bytes() != data:
            return path, len(data), "写盘回读不一致"
    except OSError as exc:
        return path, len(data), str(exc)
    return path, len(data), None


def ocr_gates(stats) -> list:
    """Gates → `[(name, passed, description)]` (aligned with `selftest_meeting_flow.meeting_gates`)."""
    general_ok = (stats["general_rc"] == 0
                  and bool(str(stats["general_text"]).strip()))
    general_detail = (f"rc={stats['general_rc']} "
                      f"text_len={len(str(stats['general_text']).strip())}")
    if stats["general_rc"] != 0:
        general_detail += f"（{classify(stats['general_rc'])}）"

    translate_ok = stats["translate_rc"] == 0 and stats["translate_items"] >= 1
    translate_detail = f"rc={stats['translate_rc']} items={stats['translate_items']}"
    if stats["translate_rc"] != 0:
        translate_detail += f"（{classify(stats['translate_rc'])}）"

    table_data_ok = stats["table_cells"] >= 1 or stats["table_excel_bytes"] > 0
    export_ok = True
    export_detail = "无 Excel 数据（cells 非空亦可）"
    if stats["table_excel_bytes"] > 0:
        path = pathlib.Path(stats["table_export_path"] or "")
        export_ok = (stats["table_export_error"] is None and path.is_file()
                     and path.stat().st_size == stats["table_excel_bytes"])
        export_detail = (f"bytes={stats['table_excel_bytes']} path={path}"
                         if export_ok else f"写盘校验失败: {stats['table_export_error']}")
    table_ok = stats["table_rc"] == 0 and table_data_ok and export_ok
    table_detail = (f"rc={stats['table_rc']} cells={stats['table_cells']} "
                    f"{export_detail}")
    if stats["table_rc"] != 0:
        table_detail += f"（{classify(stats['table_rc'])}）"

    document_ok = stats["document_pages"] >= 1
    document_detail = (f"pages={stats['document_pages']} "
                       f"items={stats['document_items']} "
                       f"start_rc={stats['document_start_rc']}")
    if not document_ok:
        if stats["document_start_rc"] not in (0, None):
            document_detail += f"（{classify(stats['document_start_rc'])}）"
        if stats["document_error"]:
            document_detail += f" {stats['document_error']}"

    return [
        ("general rc==0 且 text 非空", general_ok, general_detail),
        ("translate rc==0 且 items ≥1", translate_ok, translate_detail),
        ("table rc==0 且 cells/excel 非空且写盘校验", table_ok, table_detail),
        ("document pages ≥1", document_ok, document_detail),
        ("清理调用无绑定异常", not stats["cleanup_errors"],
         f"{len(stats['cleanup_errors'])} 条"
         + (f"：{stats['cleanup_errors'][:3]}" if stats["cleanup_errors"] else "")),
    ]


def run_general(ocr, image, stats) -> None:
    print("\n=== [1/4] 通用 OCR（general 同步）===")
    try:
        code, payload = ocr.general({"image_path": str(image)})
    except Exception as exc:  # noqa: BLE001 binding-layer exceptions are recorded as failures as-is
        stats["general_rc"] = None
        stats["general_error"] = str(exc)
        print(f"  [general] 绑定异常: {exc}")
        return
    stats["general_rc"] = code
    stats["general_error"] = ocr.last_error() if code != 0 else ""
    stats["general_text"] = str((payload or {}).get("text") or "")
    paragraphs = (payload or {}).get("paragraphs") or []
    stats["general_paragraphs"] = len([p for p in paragraphs
                                       if isinstance(p, dict)])
    if code == 0:
        preview = stats["general_text"].replace("\n", " ")[:80]
        print(f"  [general] code=0 paragraphs={stats['general_paragraphs']} "
              f"text={preview!r}")
    else:
        print(f"  [general] code={code}（{classify(code)}）: {stats['general_error']}")


def run_translate(ocr, image, stats) -> None:
    print("\n=== [2/4] 翻译 OCR（translate 同步）===")
    request = {"images": [{"image_path": str(image)}], "t_from": "auto",
               "t_to": OCR_TRANSLATE_TARGETS[0][1]}
    try:
        code, payload = ocr.translate(request)
    except Exception as exc:  # noqa: BLE001
        stats["translate_rc"] = None
        stats["translate_error"] = str(exc)
        print(f"  [translate] 绑定异常: {exc}")
        return
    stats["translate_rc"] = code
    stats["translate_error"] = ocr.last_error() if code != 0 else ""
    items = [item for item in (payload or {}).get("items") or []
             if isinstance(item, dict)]
    stats["translate_items"] = len(items)
    if code == 0:
        for item in items[:3]:
            source = str(item.get("text") or "").replace("\n", " ")[:30]
            target = str(item.get("translate") or "").replace("\n", " ")[:30]
            print(f"  [translate] {source!r} → {target!r}")
        print(f"  [translate] code=0 items={len(items)}")
    else:
        print(f"  [translate] code={code}（{classify(code)}）: {stats['translate_error']}")


def run_table(ocr, image, stats, out_dir) -> None:
    print("\n=== [3/4] 表格 OCR（table 同步 + Excel 写盘校验）===")
    try:
        code, payload = ocr.table({"image_path": str(image)})
    except Exception as exc:  # noqa: BLE001
        stats["table_rc"] = None
        stats["table_error"] = str(exc)
        print(f"  [table] 绑定异常: {exc}")
        return
    stats["table_rc"] = code
    stats["table_error"] = ocr.last_error() if code != 0 else ""
    payload = payload or {}
    stats["table_cells"] = len([cell for cell in payload.get("cells") or []
                                if isinstance(cell, dict)])
    if code != 0:
        print(f"  [table] code={code}（{classify(code)}）: {stats['table_error']}")
        return
    path, size, error = write_table_export(payload.get("excel_base64"), out_dir)
    stats["table_export_path"] = str(path) if path else None
    stats["table_excel_bytes"] = size
    stats["table_export_error"] = error
    if path is not None:
        prune_selftest_files(out_dir)
    print(f"  [table] code=0 cells={stats['table_cells']} excel_bytes={size} "
          + (f"export={path}" if path else "无 Excel 数据")
          + (f" 错误: {error}" if error else ""))


def run_document(ocr, image, stats, timeout) -> None:
    print("\n=== [4/4] 文档 OCR（document 异步句柄）===")
    events: queue.Queue = queue.Queue()

    def on_event(kind, raw, _user):
        events.put((kind, bytes(raw) if raw else b""))

    handle = None
    try:
        try:
            handle = ocr.document_create(on_event)
        except Exception as exc:  # noqa: BLE001
            stats["document_error"] = f"create 异常: {exc}"
            print(f"  [document] create 异常: {exc}")
            return
        try:
            rc = ocr.document_start(handle, {"images": [{"image_path": str(image)}]})
        except Exception as exc:  # noqa: BLE001
            stats["document_start_rc"] = None
            stats["document_error"] = f"start 异常: {exc}"
            print(f"  [document] start 异常: {exc}")
            return
        stats["document_start_rc"] = rc
        if rc != 0:
            stats["document_error"] = ocr.last_error()
            print(f"  [document] start rc={rc}（{classify(rc)}）: "
                  f"{stats['document_error']}")
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                kind, raw = events.get(timeout=0.2)
            except queue.Empty:
                continue
            stats["document_events"][kind] = (
                stats["document_events"].get(kind, 0) + 1)
            try:
                msg = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, UnicodeDecodeError):
                msg = {}
            if kind == OCR_EVENT_PAGE:
                data = msg.get("data") or {}
                page = data.get("page")
                items = [item for item in data.get("items") or []
                         if isinstance(item, dict)]
                stats["document_pages"] = max(
                    stats["document_pages"], int(page or 0))
                stats["document_items"] += len(items)
                preview = " / ".join(
                    str(item.get("text") or "")[:20] for item in items[:3])
                print(f"  [document] page {page}/{data.get('total')} "
                      f"items={len(items)} {preview}")
            elif kind == OCR_EVENT_COMPLETE:
                pages = (msg.get("data") or {}).get("pages")
                stats["document_pages"] = max(
                    stats["document_pages"], int(pages or 0))
                print(f"  [document] complete pages={pages}")
                return
            elif kind == OCR_EVENT_ERROR:
                code = msg.get("code")
                stats["document_error"] = (f"code={code}（{classify(code)}）: "
                                           f"{msg.get('data')}")
                print(f"  [document] error {stats['document_error']}")
                return
            else:
                print(f"  [document] log: {raw.decode('utf-8', 'replace')[:120]}")
        stats["document_error"] = f"等待超时（{timeout:g}s）"
        print(f"  [document] {stats['document_error']}，提交取消…")
        try:
            ocr.document_cancel(handle)
        except Exception as exc:  # noqa: BLE001
            stats["cleanup_errors"].append(f"document cancel: {exc}")
    finally:
        if handle is not None:
            try:
                ocr.document_destroy(handle)
            except Exception as exc:  # noqa: BLE001
                stats["cleanup_errors"].append(f"document destroy: {exc}")


def evidence_text(stats, gates) -> str:
    """Self-test record text (summarizes screenshots/device/gate details)."""
    lines = [
        f"ocr selftest {_stamp()}",
        f"image: {stats.get('image')}",
        f"device: {stats.get('device')}",
    ]
    for name, passed, detail in gates:
        lines.append(f"[{'PASS' if passed else 'FAIL'}] {name}: {detail}")
    return "\n".join(lines) + "\n"


def write_evidence(stats, gates, out_dir: pathlib.Path):
    """Write the `ocr_selftest_<ts>.txt` summary record; returns `(path, error)`."""
    path = out_dir / f"ocr_selftest_{_stamp()}.txt"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(evidence_text(stats, gates), encoding="utf-8")
    except OSError as exc:
        return path, str(exc)
    prune_selftest_files(out_dir)
    return path, None


def print_summary(stats, gates, evidence_path) -> bool:
    print("\n=== 汇总 ===")
    print(f"图片: {stats.get('image')}；设备: {stats.get('device')}")
    print(f"general: rc={stats.get('general_rc')} "
          f"text_len={len(str(stats.get('general_text') or '').strip())} "
          f"paragraphs={stats.get('general_paragraphs', 0)}")
    print(f"translate: rc={stats.get('translate_rc')} "
          f"items={stats.get('translate_items', 0)}")
    print(f"table: rc={stats.get('table_rc')} cells={stats.get('table_cells', 0)} "
          f"excel_bytes={stats.get('table_excel_bytes', 0)} "
          f"export={stats.get('table_export_path')}")
    print(f"document: start_rc={stats.get('document_start_rc')} "
          f"pages={stats.get('document_pages', 0)} "
          f"items={stats.get('document_items', 0)} "
          f"events={_fmt_counts(stats.get('document_events', {}))}")
    if stats.get("cleanup_errors"):
        print(f"绑定异常: {'; '.join(stats['cleanup_errors'])}")
    if evidence_path:
        print(f"留证 TXT: {evidence_path}")
    print("\n门槛:")
    for name, passed, detail in gates:
        print(f"  [{PASS if passed else FAIL}] {name}：{detail}")
    overall = bool(gates) and all(passed for _, passed, _ in gates)
    print(f"\n结论: {'全部门槛通过' if overall else '存在未通过门槛'}"
          f"（退出码 {0 if overall else 1}）")
    return overall


def _load_image(args):
    """--image path or --from-screen screenshot; returns a Path; raises RuntimeError on failure."""
    if args.from_screen:
        out_dir = pathlib.Path(__file__).resolve().parent / "logs"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"ocr_selftest_screen_{_stamp()}.png"
        try:
            result = subprocess.run(["screencapture", "-x", str(path)],
                                    capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"screencapture 调用失败: {exc}") from exc
        if result.returncode != 0 or not path.is_file():
            raise RuntimeError(
                f"screencapture 失败 rc={result.returncode}: {result.stderr.strip()}")
        return path
    return pathlib.Path(args.image)


def main(argv=None) -> int:
    args = parse_args(argv)
    print("=== MSpeech UIdemo OCR 真机自测（单图四链路，无 UI）===")
    invalid = validate_args(args)
    if invalid:
        print(f"[FAIL] {invalid}")
        return 1
    try:
        image = _load_image(args)
    except RuntimeError as exc:
        print(f"[FAIL] {exc}")
        return 1
    print(f"[img] {image}（{image.stat().st_size} 字节）")

    try:
        sdk_dir = pathlib.Path(args.sdk_dir) if args.sdk_dir else locate_sdk_dir()
    except FileNotFoundError as exc:
        print(f"[FAIL] 未找到 SDK 动态库产物: {exc}")
        return 1
    print(f"[sdk] 目录: {sdk_dir}")
    try:
        dm = DeviceManagerLib(sdk_dir)
        ocr = OcrLib(sdk_dir)
    except (OSError, AttributeError) as exc:
        print(f"[FAIL] 动态库加载失败: {exc}")
        return 1
    print(f"[sdk] ABI: dm={dm.abi_version()} ocr={ocr.abi_version()}")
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

    stats = {
        "image": str(image), "device": None,
        "general_rc": None, "general_text": "", "general_paragraphs": 0,
        "general_error": "",
        "translate_rc": None, "translate_items": 0, "translate_error": "",
        "table_rc": None, "table_cells": 0, "table_error": "",
        "table_excel_bytes": 0, "table_export_path": None,
        "table_export_error": None,
        "document_start_rc": None, "document_pages": 0, "document_items": 0,
        "document_error": "", "document_events": {},
        "cleanup_errors": [],
    }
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
            print(f"[warn] 无就绪设备（等待 {args.ready_timeout:g}s）："
                  "general/translate/document 将以 -31 拒绝（表格链路无需设备仍执行）。")
        else:
            print(f"[ready] 就绪设备: {addr}")
        stats["device"] = addr

        run_general(ocr, image, stats)
        _drain_discard(dm_events)
        run_translate(ocr, image, stats)
        _drain_discard(dm_events)
        run_table(ocr, image, stats, out_dir)
        _drain_discard(dm_events)
        run_document(ocr, image, stats, args.document_timeout)
        _drain_discard(dm_events)

        gates = ocr_gates(stats)
        evidence_path, evidence_error = write_evidence(stats, gates, out_dir)
        if evidence_error:
            print(f"[warn] 留证写入失败: {evidence_error}")
        return 0 if print_summary(stats, gates, evidence_path) else 1
    except KeyboardInterrupt:
        print("\n[中断] Ctrl+C，正在清理会话与设备管理器…")
        return 130
    finally:
        cleanup(dm, dm_handle)
        _drain_discard(dm_events)


if __name__ == "__main__":
    raise SystemExit(main())
