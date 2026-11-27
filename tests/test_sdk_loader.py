# -*- encoding: utf-8 -*-
"""UIdemo hardware-free smoke test: dynamic library locating/loading, ABI, MAC conversion, display names, and manager lifecycle.

Usage:
    python tests/test_sdk_loader.py
"""
import contextlib
import os
import pathlib
import platform
import sys
import tempfile
import time
import unittest.mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from sdk_loader import (
    DeviceManagerLib,
    DmConfig,
    bytes_to_mac_str,
    has_ble_library,
    locate_sdk_dir,
    mac_little,
    mac_str_to_bytes,
)


@contextlib.contextmanager
def _temp_debug_log(max_bytes=None, filename="voice_debug.log"):
    """Temporarily point the app's debug log output path to tempfile (to avoid polluting the repository)."""
    import app as app_module

    with tempfile.TemporaryDirectory() as tmp:
        log_dir = pathlib.Path(tmp)
        patches = [
            unittest.mock.patch.object(app_module, "LOG_DIR", log_dir),
            unittest.mock.patch.object(app_module, "LOG_FILE", log_dir / filename),
        ]
        if max_bytes is not None:
            patches.append(unittest.mock.patch.object(
                app_module, "LOG_FILE_MAX_BYTES", max_bytes))
        for patcher in patches:
            patcher.start()
        try:
            yield log_dir / filename
        finally:
            for patcher in reversed(patches):
                patcher.stop()


def test_locate_and_abi():
    sdk_dir = locate_sdk_dir()
    dm = DeviceManagerLib(sdk_dir)
    assert dm.abi_version() == 2, dm.abi_version()
    print(f"[ok] 定位动态库: {sdk_dir} (ABI v{dm.abi_version()})")


def test_ble_library_detection():
    sdk_dir = locate_sdk_dir()
    present = has_ble_library(sdk_dir)
    print(f"[ok] BLE 兄弟库探测: {'内建' if present else 'USB-only 产物（未包含）'}")


def test_build_info_channel():
    dm = DeviceManagerLib()
    info = dm.build_info()
    assert info, "build_info_json 调用失败"
    if os.environ.get("MSPEECH_CHANNEL"):
        # Runtime environment variable override: channel changes, build_channel keeps its compile-time value
        assert info["channel"] == os.environ["MSPEECH_CHANNEL"], info
        assert info["overridden_by_env"] is True, info
    else:
        assert info["channel"] == info["build_channel"], info
    assert info["build_channel"] == "mspeech", info
    if info["channel"] == "mspeech":
        # The default channel keeps the historical VID/PID
        assert info["usb"] == {"vendor_id": 9344, "product_id": 26264}, info
    assert info["version"] == info["build_version"], info
    print(f"[ok] 渠道/版本信息: channel={info['channel']} version={info['version']} "
          f"vid/pid={info['usb']['vendor_id']:#04x}/{info['usb']['product_id']:#04x}")


def test_mac_roundtrip():
    raw = bytes([0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF])
    mac_str = bytes_to_mac_str(raw)          # ffeeddccbbaa
    assert mac_str == "ffeeddccbbaa", mac_str
    assert mac_str_to_bytes("ff:ee:dd:cc:bb:aa") == raw
    assert mac_str_to_bytes(mac_str) == raw
    assert mac_little("aabbccddeeff") == "ffeeddccbbaa"
    print("[ok] MAC 转换 roundtrip")


def test_display_name():
    from app import device_display_name

    assert device_display_name("3#ffeeddccbbaa", {"product_no": "1044", "mac": "ff:ee:dd:cc:bb:aa"}) == "1044_FFEEDDCCBBAA"
    assert device_display_name("7", {"device_type": "dongle",
                                     "receiver": {"dongle_product_no": "5000", "dongle_mac": "aa:bb:cc:dd:ee:ff"}}) == "5000_AABBCCDDEEFF"
    assert device_display_name("somekey", {}) == "somekey"
    print("[ok] 展示名格式化")


def test_led_payload():
    from app import build_led_payload

    # Off: no color data, duration 0.
    assert build_led_payload(0, 2, [[0, 255, 255]]) == (0, 0, b"")
    # Solid color: duration 0, highlight keeps its original value, medium brightness ×2/3.
    assert build_led_payload(1, 2, [[0, 255, 255]]) == (1, 0, bytes([0, 255, 255]))
    assert build_led_payload(1, 1, [[0, 255, 255]]) == (1, 0, bytes([0, 170, 170]))
    assert build_led_payload(1, 0, [[255, 0, 0]]) == (1, 0, bytes([85, 0, 0]))
    # Breathing two-color: duration 3000, 6 bytes; if both colors are identical it degrades to 3 bytes.
    assert build_led_payload(3, 2, [[0, 255, 255], [255, 0, 0]]) == (
        3, 3000, bytes([0, 255, 255, 255, 0, 0]))
    assert build_led_payload(3, 2, [[1, 2, 3], [1, 2, 3]]) == (3, 3000, bytes([1, 2, 3]))
    print("[ok] 灯光 payload（关闭/单色/呼吸双色）")


def test_theme_parsing():
    from app import theme_brightness_level, theme_primary_color

    assert theme_brightness_level({"brightness": 255}) == 2
    assert theme_brightness_level({"brightness": 170}) == 1
    assert theme_brightness_level({"brightness": 85}) == 0
    assert theme_brightness_level(None) is None
    assert theme_brightness_level([1, 2, 3]) is None
    # Brightness-removal encoding: 170→255, 85→255.
    assert theme_primary_color({"light_effect": 1, "rgb": [170, 0, 0], "brightness": 170}) == [255, 0, 0]
    assert theme_primary_color({"light_effect": 1, "rgb": [0, 85, 85], "brightness": 85}) == [0, 255, 255]
    assert theme_primary_color({"light_effect": 3, "rgb": [1, 2, 3], "brightness": 255}) == [1, 2, 3]
    assert theme_primary_color({}) is None
    print("[ok] theme 亮度/颜色解析")


def test_build_label_text():
    from app import build_label_text

    assert build_label_text({}) == ""
    assert build_label_text({"channel": "mspeech", "version": "0.1.0"}) == "mspeech v0.1.0"
    assert build_label_text({"channel": "x", "version": "1", "overridden_by_env": True}) == "x v1 (env)"
    print("[ok] 状态栏渠道/版本文本")


def test_reset_binding():
    import sdk_loader

    assert "reset_dongle_device" in sdk_loader.ARGTYPES, "ARGTYPES 缺 reset_dongle_device"
    assert "set_ftp_transfer" in sdk_loader.ARGTYPES, "ARGTYPES 缺 set_ftp_transfer"
    assert "get_unsynced_file_count" in sdk_loader.ARGTYPES, \
        "ARGTYPES 缺 get_unsynced_file_count"
    assert "get_wifi_credentials" in sdk_loader.ARGTYPES, "ARGTYPES 缺 get_wifi_credentials"
    assert "request_work_mode" in sdk_loader.ARGTYPES, "ARGTYPES 缺 request_work_mode"
    assert "request_connected_devices" in sdk_loader.ARGTYPES, \
        "ARGTYPES 缺 request_connected_devices"
    assert len(sdk_loader.ARGTYPES) == 53, len(sdk_loader.ARGTYPES)
    dm = DeviceManagerLib()
    # _bind has already resolved symbols per ARGTYPES: resolving successfully means the library exports match the bindings.
    assert callable(dm._lib.mspeech_dm_reset_dongle_device)
    assert callable(dm._lib.mspeech_dm_get_unsynced_file_count)
    # Passing a str as the session key must work (ctypes c_char_p only accepts bytes, which once caused
    # removing a "connected" device to report `argument 2: TypeError: wrong type`);
    # A null handle returns -20 (invalid handle) per contract; the key point is that it must not raise a ctypes argument error.
    assert dm.disconnect(None, "3#ffeeddccbbaa") == -20, dm.last_error()
    assert dm.disconnect(None, b"3#ffeeddccbbaa") == -20, dm.last_error()
    assert dm.connect(None, "3#ffeeddccbbaa") == -20, dm.last_error()
    assert dm.get_unsynced_file_count(None, "3#ffeeddccbbaa") == -20, dm.last_error()
    print("[ok] device_manager 复位 ABI 绑定 + connect/disconnect key 编码（str/bytes）")


# Expected key set for cloud bindings (matches the official ARGTYPES; assertable in the standalone distribution environment as well).
_VOICE_EXPORTS = (
    "abi_version", "last_error", "set_app_version",
    "iat_create", "iat_start", "iat_put_audio", "iat_end", "iat_stop", "iat_destroy",
    "aiui_create", "aiui_start", "aiui_put_audio", "aiui_end", "aiui_stop", "aiui_destroy",
    "rtasr_create", "rtasr_start", "rtasr_put_audio", "rtasr_end", "rtasr_stop", "rtasr_destroy",
    "ost_create", "ost_transcribe", "ost_cancel", "ost_destroy",
)
_TRANSLATOR_EXPORTS = (
    "abi_version", "last_error", "set_app_version", "detect", "translate_mt",
    "at_create", "at_start", "at_set_context_json", "at_cancel", "at_destroy",
)
_TTS_EXPORTS = (
    "abi_version", "last_error", "set_app_version", "get_speakers_json",
    "create", "start", "play", "audition",
    "pause_playback", "resume_playback", "stop", "destroy",
    # ABI 2: output device / playback status queries and PCM streaming interface
    "get_output_devices_json", "set_output_device", "get_playback_state_json",
    "pcm_stream_open", "pcm_stream_write", "pause_stream", "resume_stream",
    "stop_stream", "stop_playback",
)
_OCR_EXPORTS = (
    "abi_version", "last_error", "set_app_version", "general", "translate", "table",
    "document_create", "document_start", "document_cancel", "document_destroy",
)
_CLIPBOARD_EXPORTS = (
    "abi_version", "last_error", "write_text", "write_text_verified", "read_text",
    "write_png", "write_image_rgba", "backup", "restore",
    "backup_create", "restore_backup", "backup_destroy",
    "clear", "change_count", "deliver_text",
)
_SELECTION_EXPORTS = (
    "abi_version", "last_error", "get_text", "is_focused_element_editable",
    "monitor_create", "monitor_start", "monitor_set_mouse_callback",
    "monitor_set_mouse_move_enabled", "monitor_stop", "monitor_destroy",
    "check_permissions",
)
_CAPTURE_EXPORTS = (
    "abi_version", "last_error",
    "create", "start", "stop", "stop_ex", "destroy", "check_permissions",
)
_TRANSFER_EXPORTS = (
    "abi_version", "last_error",
    "create", "start", "continue", "cancel", "status", "destroy", "notify_device_action",
    # ABI 2: command_id-correlated forwarding, disconnection notification, unsynced count and synced list
    "notify_device_action_correlated", "notify_device_disconnected",
    "capability", "query_unsynced_count", "notify_unsynced_count",
    "mark_deleted_local", "synced_names", "is_synced",
)


def _official_argtypes():
    """Repository-official binding ARGTYPES (`src/mspeech_sdk/`); returns None in the standalone distribution environment."""
    src_dir = pathlib.Path(__file__).resolve().parents[1] / "src"
    if not (src_dir / "mspeech_sdk" / "mspeech_voice.py").is_file():
        return None
    sys.path.insert(0, str(src_dir))
    try:
        from mspeech_sdk.mspeech_capture import ARGTYPES as capture_types
        from mspeech_sdk.mspeech_clipboard import ARGTYPES as clipboard_types
        from mspeech_sdk.mspeech_ocr import ARGTYPES as ocr_types
        from mspeech_sdk.mspeech_selection import ARGTYPES as selection_types
        from mspeech_sdk.mspeech_transfer import ARGTYPES as transfer_types
        from mspeech_sdk.mspeech_translator import ARGTYPES as translator_types
        from mspeech_sdk.mspeech_tts import ARGTYPES as tts_types
        from mspeech_sdk.mspeech_voice import ARGTYPES as voice_types
    finally:
        sys.path.remove(str(src_dir))
    return (voice_types, translator_types, tts_types, ocr_types,
            clipboard_types, selection_types, capture_types, transfer_types)


def _official_ocr_module():
    """Repository-official OCR binding module (`src/mspeech_sdk/mspeech_ocr.py`); returns None in the standalone distribution environment."""
    src_dir = pathlib.Path(__file__).resolve().parents[1] / "src"
    if not (src_dir / "mspeech_sdk" / "mspeech_ocr.py").is_file():
        return None
    sys.path.insert(0, str(src_dir))
    try:
        from mspeech_sdk import mspeech_ocr
    finally:
        sys.path.remove(str(src_dir))
    return mspeech_ocr


def test_cloud_bindings():
    import ctypes as c

    import sdk_loader

    assert len(sdk_loader.VOICE_ARGTYPES) == 25, len(sdk_loader.VOICE_ARGTYPES)
    assert len(sdk_loader.TRANSLATOR_ARGTYPES) == 10, len(sdk_loader.TRANSLATOR_ARGTYPES)
    assert len(sdk_loader.TTS_ARGTYPES) == 21, len(sdk_loader.TTS_ARGTYPES)
    assert len(sdk_loader.OCR_ARGTYPES) == 10, len(sdk_loader.OCR_ARGTYPES)
    assert set(sdk_loader.VOICE_ARGTYPES) == set(_VOICE_EXPORTS)
    assert set(sdk_loader.TRANSLATOR_ARGTYPES) == set(_TRANSLATOR_EXPORTS)
    assert set(sdk_loader.TTS_ARGTYPES) == set(_TTS_EXPORTS)
    assert set(sdk_loader.OCR_ARGTYPES) == set(_OCR_EXPORTS)
    assert sdk_loader.VOICE_ARGTYPES["last_error"] == [c.c_char_p, c.c_int32]
    assert sdk_loader.TRANSLATOR_ARGTYPES["last_error"] == [c.c_char_p, c.c_int32]
    assert sdk_loader.TTS_ARGTYPES["last_error"] == [c.c_char_p, c.c_int32]
    assert sdk_loader.OCR_ARGTYPES["last_error"] == [c.c_char_p, c.c_int32]
    assert sdk_loader.VOICE_ARGTYPES["iat_put_audio"][1] == c.POINTER(c.c_uint8)
    assert sdk_loader.VOICE_ARGTYPES["aiui_create"] == [
        c.c_char_p, sdk_loader.VOICE_CB, sdk_loader.P, c.POINTER(c.c_void_p)]
    assert sdk_loader.VOICE_ARGTYPES["aiui_put_audio"] == [
        sdk_loader.P, c.POINTER(c.c_uint8), c.c_int32]
    assert sdk_loader.TTS_ARGTYPES["create"][1] is sdk_loader.TTS_EVENT_CB
    assert sdk_loader.TTS_ARGTYPES["create"][2] is sdk_loader.TTS_AUDIO_CB
    assert sdk_loader.TTS_ARGTYPES["audition"] == [sdk_loader.P, c.c_int32, c.c_char_p]
    assert sdk_loader.OCR_ARGTYPES["general"] == [c.c_char_p, c.c_char_p, c.c_int32]
    assert sdk_loader.OCR_ARGTYPES["document_create"] == [
        sdk_loader.OCR_CB, sdk_loader.P, c.POINTER(c.c_void_p)]
    assert sdk_loader.OCR_ARGTYPES["document_start"] == [sdk_loader.P, c.c_char_p]
    assert hasattr(sdk_loader.DeviceManagerLib, "start_record")
    assert hasattr(sdk_loader.DeviceManagerLib, "stop_record")

    official = _official_argtypes()
    if official is None:
        print("[skip] 非仓库环境（无 src/mspeech_sdk），跳过官方绑定逐条对比")
    else:
        for ours, theirs, label in (
            (sdk_loader.VOICE_ARGTYPES, official[0], "voice"),
            (sdk_loader.TRANSLATOR_ARGTYPES, official[1], "translator"),
            (sdk_loader.TTS_ARGTYPES, official[2], "tts"),
            (sdk_loader.OCR_ARGTYPES, official[3], "ocr"),
            (sdk_loader.CLIPBOARD_ARGTYPES, official[4], "clipboard"),
            (dict(sdk_loader.SELECTION_ARGTYPES, **sdk_loader.SELECTION_OPTIONAL_ARGTYPES), official[5], "selection"),
            (sdk_loader.CAPTURE_ARGTYPES, official[6], "capture"),
            (sdk_loader.TRANSFER_ARGTYPES, official[7], "transfer"),
        ):
            assert set(ours) == set(theirs), label
            for name in ours:
                assert ours[name] == theirs[name], (label, name, ours[name], theirs[name])

    # Artifact is loadable (a missing file/symbol fails right here).
    voice = sdk_loader.VoiceLib()
    translator = sdk_loader.TranslatorLib()
    tts = sdk_loader.TtsLib()
    ocr = sdk_loader.OcrLib()
    assert voice.abi_version() == 1, voice.abi_version()
    assert translator.abi_version() == 1, translator.abi_version()
    assert tts.abi_version() == 2, tts.abi_version()
    assert ocr.abi_version() == 1, ocr.abi_version()
    assert isinstance(voice.last_error(), str)
    assert isinstance(translator.last_error(), str)
    assert isinstance(tts.last_error(), str)
    assert isinstance(ocr.last_error(), str)

    # iat lifecycle: create (offline, no network) holds the callback; it is released after destroy.
    events = []

    def on_voice_event(event_type, json_bytes, _user):
        events.append(event_type)

    handle = voice.create("iat", {}, on_voice_event)
    assert handle.value in voice._callbacks
    assert voice.destroy("iat", handle) == 0
    assert handle.value not in voice._callbacks
    # Session identity token is passed through c_void_p: the int must be accepted by ctypes (the callback returns it as-is).
    handle = voice.create("iat", {}, on_voice_event, user=42)
    assert voice.destroy("iat", handle) == 0

    # aiui lifecycle: create (scene config, offline) / put_audio / idle end / stop / destroy.
    handle = voice.create("aiui", {"scene": "kejia"}, on_voice_event)
    assert handle.value in voice._callbacks
    assert voice.put_audio("aiui", handle, b"\x00\x00") == 0
    assert voice.end("aiui", handle) == -21, "空闲 aiui end 必须回 -21"
    assert voice.stop("aiui", handle) == -21, "空闲 aiui stop 必须回 -21"
    assert voice.destroy("aiui", handle) == 0
    assert handle.value not in voice._callbacks

    # tts lifecycle: create (offline, no network) holds both event/audio callbacks; they are released after destroy.
    tts_events = []
    tts_audio = []

    def on_tts_event(kind, json_bytes, _user):
        tts_events.append(kind)

    def on_tts_audio(data, size, _user):
        tts_audio.append(size)

    tts_handle = tts.create({}, on_tts_event, audio_cb=on_tts_audio)
    assert tts_handle.value in tts._callbacks
    assert tts.callback_count() == 1
    assert tts.destroy(tts_handle) == 0
    assert tts_handle.value not in tts._callbacks
    assert tts.callback_count() == 0
    print(f"[ok] cloud 绑定（voice {len(sdk_loader.VOICE_ARGTYPES)} 项 / "
          f"translator {len(sdk_loader.TRANSLATOR_ARGTYPES)} 项 / "
          f"tts {len(sdk_loader.TTS_ARGTYPES)} 项 / "
          f"ocr {len(sdk_loader.OCR_ARGTYPES)} 项）+ 录音包装 + "
          f"dylib 加载（ABI v{voice.abi_version()}）+ iat/tts create/destroy 生命周期")


def test_ocr_binding():
    """OCR lifecycle: document create holds the callback → idle cancel -21 → destroy releases references.

    Zero writes on synchronous failure (auth check comes first at -31, no network) is not repeated here (covered by the binding smoke test); this case locks down
    handle ownership and single-destroy semantics; a NULL handle returns -20 per contract.
    """
    import ctypes as c
    import inspect
    import json as _json

    import sdk_loader

    # Buffer policy prevents drift: UIdemo's OCR output limit matches (or is wider than) the official binding's—
    # The table's excel_base64 may be large; the official 1MB limit would trigger a full-round resend (O8 review).
    official = _official_ocr_module()
    if official is None:
        print("[skip] 非仓库环境（无 src/mspeech_sdk），跳过官方 OCR 缓冲策略对比")
    else:
        assert sdk_loader._OUT_MAX >= official._OUT_MAX, (
            sdk_loader._OUT_MAX, official._OUT_MAX)
        # Dead parameter cleanup: synchronous interfaces are now uniformly estimated internally by _sync_json from the input start; `initial` is no longer accepted.
        assert "initial" not in inspect.signature(sdk_loader.OcrLib._sync_json).parameters
        assert "initial" not in inspect.signature(official.OcrLib._sync_json).parameters

    ocr = sdk_loader.OcrLib()
    events = []

    def on_ocr_event(kind, json_bytes, _user):
        events.append(kind)

    handle = ocr.document_create(on_ocr_event)
    assert handle.value, "document create 应返回非空 handle"
    assert handle.value in ocr._callbacks
    assert ocr.callback_count() == 1
    assert ocr.document_cancel(handle) == -21, "空闲 document cancel 必须回 -21"
    assert ocr.document_destroy(handle) == 0
    assert handle.value not in ocr._callbacks
    assert ocr.callback_count() == 0

    # NULL handle: cancel/destroy → -20; create with a missing callback pointer → -13 and writes a NULL handle.
    assert ocr._lib.mspeech_ocr_document_cancel(None) == -20
    assert ocr._lib.mspeech_ocr_document_destroy(None) == -20
    out = c.c_void_p()
    ret = ocr._lib.mspeech_ocr_document_create(sdk_loader.OCR_CB(), None, c.byref(out))
    assert ret == -13 and not out.value

    # Zero writes on synchronous failure (-31, no network): the sentinel buffer is preserved, last_error contains the auth reason.
    request = _json.dumps({"image_base64": "iVBORw0KGgo="}).encode("utf-8")
    sentinel = c.create_string_buffer(b"\x7f" * 64, 64)
    assert ocr._lib.mspeech_ocr_general(request, sentinel, 64) == -31, ocr.last_error()
    assert sentinel.raw == b"\x7f" * 64, "失败路径不得写入 out 缓冲"
    assert "serial_no" in ocr.last_error(), ocr.last_error()
    print("[ok] OCR 绑定（9 项导出 / document 生命周期 / -31 零写入）")


def test_desktop_bindings():
    """Four desktop libraries (clipboard 15 / selection 11 / capture 8 / transfer 8): loading + ABI + safe parameter paths.

    Does not write to/clear the clipboard, does not start listening/capture/real transfers: only tests parameter validation and read-only interfaces
    (create(NULL) -13, idle stop/cancel -21, the two permission keys, change_count, status
    idle snapshot); per-entry ARGTYPES comparison against the official bindings is done uniformly in test_cloud_bindings.
    """
    import ctypes as c

    import sdk_loader

    assert len(sdk_loader.CLIPBOARD_ARGTYPES) == 15, len(sdk_loader.CLIPBOARD_ARGTYPES)
    assert len(sdk_loader.SELECTION_ARGTYPES) == 11, len(sdk_loader.SELECTION_ARGTYPES)
    assert len(sdk_loader.CAPTURE_ARGTYPES) == 8, len(sdk_loader.CAPTURE_ARGTYPES)
    assert len(sdk_loader.TRANSFER_ARGTYPES) == 17, len(sdk_loader.TRANSFER_ARGTYPES)
    assert set(sdk_loader.CLIPBOARD_ARGTYPES) == set(_CLIPBOARD_EXPORTS)
    assert set(sdk_loader.SELECTION_ARGTYPES) == set(_SELECTION_EXPORTS)
    assert set(sdk_loader.CAPTURE_ARGTYPES) == set(_CAPTURE_EXPORTS)
    assert set(sdk_loader.TRANSFER_ARGTYPES) == set(_TRANSFER_EXPORTS)
    assert sdk_loader.CLIPBOARD_ARGTYPES["last_error"] == [c.c_char_p, c.c_int32]
    assert sdk_loader.CLIPBOARD_ARGTYPES["write_text_verified"] == [c.c_char_p, c.c_int32]
    assert sdk_loader.CLIPBOARD_ARGTYPES["write_image_rgba"] == [
        c.POINTER(c.c_uint8), c.c_int32, c.c_int32, c.c_int32, c.c_int32]
    assert sdk_loader.CLIPBOARD_ARGTYPES["backup_create"] == [c.POINTER(c.c_void_p)]
    assert sdk_loader.CLIPBOARD_ARGTYPES["restore_backup"] == [c.c_void_p]
    assert sdk_loader.CLIPBOARD_ARGTYPES["backup_destroy"] == [c.c_void_p]
    assert sdk_loader.CLIPBOARD_ARGTYPES["deliver_text"] == [c.c_char_p, c.c_char_p]
    assert sdk_loader.SELECTION_ARGTYPES["monitor_create"] == [
        sdk_loader.SELECTION_CB, sdk_loader.P, c.POINTER(c.c_void_p)]
    assert sdk_loader.SELECTION_ARGTYPES["is_focused_element_editable"] == [
        c.POINTER(c.c_int32)]
    assert sdk_loader.SELECTION_ARGTYPES["monitor_set_mouse_callback"] == [
        sdk_loader.P, sdk_loader.SELECTION_MOUSE_CB, sdk_loader.P]
    assert sdk_loader.SELECTION_ARGTYPES["monitor_set_mouse_move_enabled"] == [
        sdk_loader.P, c.c_int32]
    assert sdk_loader.CAPTURE_ARGTYPES["create"] == [
        sdk_loader.CAPTURE_AUDIO_CB, sdk_loader.CAPTURE_EVENT_CB, sdk_loader.P,
        c.POINTER(c.c_void_p)]
    assert sdk_loader.TRANSFER_ARGTYPES["create"] == [
        sdk_loader.P, sdk_loader.TRANSFER_EVENT_CB, sdk_loader.P,
        c.POINTER(c.c_void_p)]
    assert sdk_loader.TRANSFER_ARGTYPES["status"] == [
        sdk_loader.P, c.c_char_p, c.c_int32]
    assert sdk_loader.TRANSFER_ARGTYPES["notify_device_action"] == [
        sdk_loader.P, c.c_char_p, c.c_int32, c.c_int32]

    clipboard = sdk_loader.ClipboardLib()
    selection = sdk_loader.SelectionLib()
    capture = sdk_loader.CaptureLib()
    transfer = sdk_loader.TransferLib()
    assert clipboard.abi_version() == 2, clipboard.abi_version()
    assert selection.abi_version() == 2, selection.abi_version()
    assert capture.abi_version() == 2, capture.abi_version()
    assert transfer.abi_version() == 2, transfer.abi_version()
    assert isinstance(clipboard.last_error(), str)
    assert isinstance(selection.last_error(), str)
    assert isinstance(capture.last_error(), str)
    assert isinstance(transfer.last_error(), str)

    if sys.platform not in ("darwin", "win32"):
        # Other platforms: capability interfaces short-circuit to -26 unconditionally (including NULL, before parameter validation; aligned with the Rust c_api_smoke
        # non-macos contract and the python/test_binding_smoke.py branch).
        out = c.c_void_p()
        assert clipboard._lib.mspeech_clipboard_read_text(None, 16) == -26
        assert clipboard.change_count() == -26
        assert selection._lib.mspeech_selection_monitor_create(
            sdk_loader.SELECTION_CB(), None, c.byref(out)) == -26 and not out.value
        assert selection._lib.mspeech_selection_is_focused_element_editable(None) == -26
        assert selection._lib.mspeech_selection_monitor_set_mouse_callback(
            None, sdk_loader.SELECTION_MOUSE_CB(), None) == -26
        assert selection._lib.mspeech_selection_monitor_set_mouse_move_enabled(
            None, 1) == -26
        assert capture._lib.mspeech_capture_create(
            sdk_loader.CAPTURE_AUDIO_CB(), sdk_loader.CAPTURE_EVENT_CB(),
            None, c.byref(out)) == -26 and not out.value
        assert transfer._lib.mspeech_transfer_create(
            None, sdk_loader.TRANSFER_EVENT_CB(), None, c.byref(out)) == -26 and not out.value
        for call in (
            selection.check_permissions,
            capture.check_permissions,
            lambda: selection.monitor_create(lambda *args: None),
            lambda: capture.create(lambda *args: None),
            lambda: transfer.create(lambda *args: None),
        ):
            try:
                call()
            except RuntimeError as exc:
                assert "-26" in str(exc), exc
            else:
                raise AssertionError("非 macOS 便捷层必须 raise RuntimeError(-26)")
        print(f"[ok] 桌面四库绑定（非 macOS 短路 -26）+ 加载（ABI v{clipboard.abi_version()}）")
        return

    # Read-only/parameter paths (does not touch the clipboard, does not start listening/capture, does not start real transfers).
    assert clipboard.change_count() >= 0
    perms = selection.check_permissions()
    assert set(perms) == {"accessibility", "input_monitoring"}, perms
    perms = capture.check_permissions()
    assert set(perms) == {"microphone", "screen_capture"}, perms

    # create(NULL) → -13 and writes a NULL handle on failure; the create/destroy lifecycle is purely in-memory.
    out = c.c_void_p()
    assert selection._lib.mspeech_selection_monitor_create(
        sdk_loader.SELECTION_CB(), None, c.byref(out)) == -13 and not out.value
    assert capture._lib.mspeech_capture_create(
        sdk_loader.CAPTURE_AUDIO_CB(), sdk_loader.CAPTURE_EVENT_CB(),
        None, c.byref(out)) == -13 and not out.value
    assert transfer._lib.mspeech_transfer_create(
        None, sdk_loader.TRANSFER_EVENT_CB(), None, c.byref(out)) == -13 and not out.value

    handle = selection.monitor_create(lambda *args: None)
    assert handle.value in selection._callbacks
    assert selection.monitor_destroy(handle) == 0
    assert handle.value not in selection._callbacks

    # selection ABI2: editable NULL / raw mouse interface parameters and handle lifecycle.
    assert selection._lib.mspeech_selection_is_focused_element_editable(None) == -13
    assert selection._lib.mspeech_selection_monitor_set_mouse_callback(
        None, sdk_loader.SELECTION_MOUSE_CB(), None) == -13
    assert selection._lib.mspeech_selection_monitor_set_mouse_move_enabled(None, 1) == -13
    handle = selection.monitor_create(lambda *args: None)
    assert selection._lib.mspeech_selection_monitor_set_mouse_callback(
        handle, sdk_loader.SELECTION_MOUSE_CB(), None) == 0
    assert selection._lib.mspeech_selection_monitor_set_mouse_move_enabled(handle, 1) == 0
    assert selection.monitor_destroy(handle) == 0

    handle = capture.create(lambda *args: None)
    assert handle.value in capture._callbacks
    assert capture.stop(handle) == -21
    assert capture.destroy(handle) == 0
    assert handle.value not in capture._callbacks

    # transfer: dm_handle None (wired available) → idle cancel -21 / status {} /
    # start with an invalid config -13 (does not start a real transfer).
    handle = transfer.create(lambda *args: None)
    assert handle.value, "transfer create 应返回非空 handle"
    assert handle.value in transfer._callbacks
    assert transfer.cancel(handle) == -21, "空闲 transfer cancel 必须回 -21"
    assert transfer.status(handle) == {}, transfer.status(handle)
    assert transfer.start(handle, "not-json") == -13, "非法 config JSON 必须回 -13"
    assert transfer.notify_device_action(handle, None, 0x9C, 1) == -13, \
        "NULL addr 必须回 -13"
    assert transfer.destroy(handle) == 0
    assert handle.value not in transfer._callbacks

    print(f"[ok] 桌面四库绑定（clipboard {len(sdk_loader.CLIPBOARD_ARGTYPES)} 项 / "
          f"selection {len(sdk_loader.SELECTION_ARGTYPES)} 项 / "
          f"capture {len(sdk_loader.CAPTURE_ARGTYPES)} 项 / "
          f"transfer {len(sdk_loader.TRANSFER_ARGTYPES)} 项）+ 加载 "
          f"（ABI v{clipboard.abi_version()}）+ create(NULL)/空闲 stop·cancel 参数路径")


def test_voice_create_user_passthrough():
    """VoiceLib.create passes user through to the C create; the default None stays compatible with existing calls."""
    import sdk_loader

    calls = []

    class _CreateFn:
        def __call__(self, config, cb, user, out):
            calls.append((config, user))
            return 0

    voice = object.__new__(sdk_loader.VoiceLib)
    voice._callbacks = {}
    voice._fn = lambda kind, op: _CreateFn()
    voice.last_error = lambda: ""
    callback = lambda *a: None

    voice.create("iat", {"a": 1}, callback, user=7)
    voice.create("iat", {}, callback)
    voice.create("aiui", {"scene": "kejia"}, callback, user=8)
    assert calls == [(b'{"a": 1}', 7), (b"{}", None),
                     ('{"scene": "kejia"}'.encode("utf-8"), 8)], calls
    assert voice._callbacks[None] is not None, "回调所有权仍按 handle 持有"
    print("[ok] VoiceLib.create user 透传（int / 默认 None / aiui kind）")


def test_voice_language_table():
    """Completeness of the 11-entry recognition language table + index/name/engine mapping (pure functions, no Tk)."""
    from constants import VOICE_LANGUAGES, voice_engine_config, voice_language

    expected = [
        (0, "普通话", "iat"), (1, "英语", "iat"), (2, "粤语", "iat"),
        (3, "四川话", "iat"), (4, "东北话", "iat"),
        (20, "江西话", "aiui"), (21, "山西话", "aiui"), (22, "客家话", "aiui"),
        (23, "苏州话", "aiui"), (25, "国语(台湾)", "aiui"), (92, "维吾尔语", "aiui"),
    ]
    assert len(VOICE_LANGUAGES) == 11, len(VOICE_LANGUAGES)
    assert [(e["index"], e["name"], e["engine"]) for e in VOICE_LANGUAGES] == expected
    assert voice_language(0) is VOICE_LANGUAGES[0]
    assert voice_language(22)["scene"] == "kejia"
    assert voice_language(24) is None and voice_language(99) is None

    assert voice_engine_config(voice_language(0)) == (
        "iat", {"language": "zh_cn", "accent": "mandarin"})
    assert voice_engine_config(voice_language(2)) == (
        "iat", {"language": "zh_cn", "accent": "cantonese"})
    assert voice_engine_config(voice_language(3)) == (
        "iat", {"language": "zh_cn", "accent": "lmz"})
    assert voice_engine_config(voice_language(4)) == (
        "iat", {"language": "zh_cn", "accent": "dongbeiese"})
    assert voice_engine_config(voice_language(20)) == ("aiui", {"scene": "nanchang"})
    assert voice_engine_config(voice_language(22)) == ("aiui", {"scene": "kejia"})
    assert voice_engine_config(voice_language(92)) == ("aiui", {"scene": "weiyu"})
    print("[ok] 识别语言表 11 项 + iat(language/accent)/aiui(scene) 映射")


def test_voice_start_engine_selection():
    """No Tk: _voice_lang_index determines the kind/config for create/start and the status line annotation."""
    import queue as _queue
    import types as _types

    from app import App

    class _Voice:
        def __init__(self):
            self.creates = []
            self.starts = []

        def create(self, kind, config, cb, user=None):
            self.creates.append((kind, config, user))
            return _types.SimpleNamespace(value=7)

        def start(self, kind, handle):
            self.starts.append((kind, handle))
            return 0

        def destroy(self, kind, handle):
            return 0

    class _Dm:
        def start_record(self, handle, addr):
            return 0

    def _run(index=None):
        states = []
        stub = _types.SimpleNamespace(
            dm=_Dm(), voice=_Voice(), handle=1,
            _translate_available=True, _voice_session=None, _pcm_dropped=0,
            _voice_token_seq=0, _voice_by_token={}, _lib_log=_queue.Queue(),
            _on_voice_event=lambda *a: None,
            _voice_stop_record_quiet=lambda addr: None,
        )
        if index is not None:
            stub._voice_lang_index = index
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._voice_set_state = lambda *a, **k: states.append(k or a)
        with _temp_debug_log():
            App._voice_start(stub, "dev-1", 1)
        return stub, stub.voice, states

    stub, voice, states = _run(22)  # Hakka → aiui scene
    assert voice.creates == [("aiui", {"scene": "kejia"}, 1)], voice.creates
    assert [kind for kind, _handle in voice.starts] == ["aiui"], voice.starts
    session = stub._voice_session
    assert session["engine"] == "aiui", session
    assert states and states[-1]["会话"].endswith("aiui(客家话)"), states

    stub, voice, states = _run(2)  # Cantonese → iat language/accent
    assert voice.creates == [
        ("iat", {"language": "zh_cn", "accent": "cantonese"}, 1)], voice.creates
    assert [kind for kind, _handle in voice.starts] == ["iat"], voice.starts
    assert stub._voice_session["engine"] == "iat", stub._voice_session
    assert states and states[-1]["会话"].endswith("iat(粤语)"), states

    stub, voice, _states = _run()  # Old stub has no _voice_lang_index: fall back to Mandarin
    assert voice.creates == [
        ("iat", {"language": "zh_cn", "accent": "mandarin"}, 1)], voice.creates
    print("[ok] 会话引擎选择（aiui scene / iat language+accent / 缺省回落普通话）")


def _platform_subdir() -> str:
    """Artifact platform subdirectory (`<os>_<arch>`, consistent with the mapping in sdk_loader)."""
    import struct

    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        arch = "arm64"
    elif sys.platform == "win32" and struct.calcsize("P") * 8 == 32:
        arch = "x86"
    else:
        arch = "x64"
    if sys.platform == "darwin":
        return f"macos_{arch}"
    if sys.platform.startswith("linux"):
        return f"linux_{arch}"
    return f"windows_{arch}"


def test_sdk_artifact_completeness():
    """Repository artifact completeness: all 14 SDK shared libraries are present in `sdk/<os>_<arch>/`.

    This repository keeps sources and artifacts together (no more embedded copies inside UIdemo), so only the canonical directory is validated;
    a full skip is allowed only when detached from the repository (the entire sdk directory does not exist).
    """
    platform_dir = _platform_subdir()
    repo = pathlib.Path(__file__).resolve().parents[1]
    canonical_dir = repo / "sdk" / platform_dir
    if not canonical_dir.is_dir():
        print(f"[skip] 非仓库环境（无 {canonical_dir}），跳过产物完整性检查")
        return
    suffix = ".dylib" if platform_dir.startswith("macos_") else (
        ".so" if platform_dir.startswith("linux_") else ".dll")
    prefix = "" if platform_dir.startswith("windows_") else "lib"
    stems = (
        "mspeech_usb", "mspeech_pcm", "mspeech_ble", "mspeech_framework",
        "mspeech_usb_manager", "mspeech_device_manager", "mspeech_voice",
        "mspeech_translator", "mspeech_tts", "mspeech_ocr",
        "mspeech_clipboard", "mspeech_selection", "mspeech_capture",
        "mspeech_transfer",
    )
    missing = [
        f"{prefix}{stem}{suffix}" for stem in stems
        if not (canonical_dir / f"{prefix}{stem}{suffix}").is_file()
    ]
    assert not missing, f"产物缺失 {missing}（{canonical_dir}）"
    print(f"[ok] sdk/{platform_dir} 产物完整（{len(stems)} 个 SDK 动态库）")


def test_event_describe():
    import json as _json

    from app import describe_event, event_payload_text

    # Button event: 8-byte little-endian i64 = button index.
    assert event_payload_text(0x06, (3).to_bytes(8, "little")) == "按键索引 3"
    assert event_payload_text(0x07, (3).to_bytes(8, "little")) == "按键索引 3"
    # Battery/charging: reported in mV, ≥5000 is treated as charging.
    assert event_payload_text(0x11, (4050).to_bytes(8, "little")) == "4050 mV"
    assert "充电中" in event_payload_text(0x11, (5200).to_bytes(8, "little"))
    assert event_payload_text(0x9D, (7).to_bytes(8, "little")) == "未同步文件 7 个"
    # Receiver events: 0x41 scan / 0x42 connection status / 0x43 disconnect.
    assert event_payload_text(
        0x41, _json.dumps({"mac": "aabbccddeeff", "device_name": "New"}).encode()
    ) == "扫描到 New (aabbccddeeff)"
    assert event_payload_text(
        0x42, _json.dumps({"mac": "aabbccddeeff", "device_name": "Mouse", "state": 1}).encode()
    ) == "已连接 Mouse (aabbccddeeff)"
    assert event_payload_text(
        0x42, _json.dumps({"mac": "aabbccddeeff", "state": 0}).encode()
    ) == "已配对 (aabbccddeeff)"
    assert event_payload_text(
        0x43, _json.dumps({"mac": "aabbccddeeff", "device_name": "Mouse"}).encode()
    ) == "断开 Mouse (aabbccddeeff)"
    # Unknown code: fall back to event code + bytes in hex.
    label, device, payload = describe_event(
        0x2C, "3#aabbccddeeff", b"\x01\x02", "1044_AABBCCDDEEFF")
    assert label == "事件码 0x2C", label
    assert device == "1044_AABBCCDDEEFF"
    assert payload == "01 02"
    label, _device, payload = describe_event(
        0x9D, "3#aabbccddeeff", (7).to_bytes(8, "little"), "1042_AABBCCDDEEFF")
    assert label == "未同步文件数", label
    assert payload == "未同步文件 7 个", payload
    print("[ok] 事件面板负载解码（按键/充电/未同步文件/连接/断开）")


def test_unsynced_file_count_orchestration():
    """Queried automatically once after 1042 becomes ready; manual refresh forces a re-query, other models do not trigger it."""
    import types as _types

    from app import App, should_query_unsynced_file_count

    class _Dm:
        def __init__(self):
            self.calls = []

        def get_unsynced_file_count(self, handle, key):
            self.calls.append((handle, key))
            return 0

    dm = _Dm()
    devices = {
        "3#1042": {"product_no": "1042"},
        "3#1044": {"product_no": "1044"},
        "3": {"device_type": "dongle", "receiver": {"dongle_product_no": "1042"}},
    }
    stub = _types.SimpleNamespace(
        handle=7, dm=dm, devices=devices, _unsynced_queried=set(),
        _authenticated=set(),
        _queue_lib_log=lambda *args: None,
        _set_status=lambda *args, **kwargs: None,
    )
    stub._request_unsynced_file_count = (
        lambda key, force=False: App._request_unsynced_file_count(stub, key, force))

    assert should_query_unsynced_file_count(devices["3#1042"]) is True
    assert should_query_unsynced_file_count(devices["3#1044"]) is False
    assert should_query_unsynced_file_count(devices["3"]) is False, "接收器 PNO 不代替子设备"

    App._maybe_query_unsynced_file_count(stub, devices)
    assert dm.calls == [], "鉴权成功前不得查询未同步文件数"

    App._remember_authentication(stub, "3#1042", (1).to_bytes(8, "little"))
    App._maybe_query_unsynced_file_count(stub, devices)
    assert dm.calls == [(7, "3#1042")], dm.calls
    App._maybe_query_unsynced_file_count(stub, devices)
    assert dm.calls == [(7, "3#1042")], "自动查询每个会话只触发一次"

    assert App._request_unsynced_file_count(stub, "3#1042", force=True) is True
    assert dm.calls == [(7, "3#1042"), (7, "3#1042")], dm.calls
    assert App._request_unsynced_file_count(stub, "3#1044", force=True) is False
    print("[ok] 1042 未同步文件数自动/手动查询编排")


def test_authentication_event_unlocks_unsynced_query():
    """0x17 auth success must enter the event pump; if missing, the automatic query waits forever."""
    import queue as _queue
    import types as _types

    from app import App

    class _Stub:
        def __getattr__(self, _name):
            return lambda *args, **kwargs: None

    stub = _Stub()
    stub._events = _queue.Queue()
    stub._events.put((0x17, "4#000004", (1).to_bytes(8, "little")))
    stub._authenticated = set()
    stub._append_event = lambda *args: None
    stub.after = lambda *args: None
    stub.handle = None
    stub._remember_authentication = (
        lambda key, raw: App._remember_authentication(stub, key, raw))

    App._drain_events(stub)
    assert stub._authenticated == {"4#000004"}, stub._authenticated
    print("[ok] 鉴权事件解锁 1042 未同步文件数自动查询")


def test_paired_entries():
    from app import paired_entries

    devices = {
        "3": {"device_type": "dongle", "receiver": {"receiver_addr": "3"}},
        "3#ffeeddccbbaa": {
            "device_type": "mouse", "conn_type": 2, "product_no": "1044",
            "mac": "ff:ee:dd:cc:bb:aa",
            "receiver": {"receiver_addr": "3"},
        },
    }
    paired = {"3": {"112233445566": {
        "mac": "112233445566", "device_name": "OfflineMouse", "state": 0}}}
    view, labels = paired_entries("3", devices, paired)
    assert set(view) == {"3#ffeeddccbbaa", "3#112233445566"}, view
    assert view["3#ffeeddccbbaa"]["connected"] is True
    assert view["3#ffeeddccbbaa"]["mac"] == "ffeeddccbbaa"
    assert view["3#112233445566"]["connected"] is False
    assert view["3#112233445566"]["mac"] == "112233445566"
    assert "已连接" in labels["3#ffeeddccbbaa"]
    assert "已配对" in labels["3#112233445566"]
    print("[ok] 已配对设备视图（会话 ∪ 事件配对表）")


def test_app_calls_use_wrapped_bindings():
    """app.py may only call explicit methods of DeviceManagerLib.

    ctypes functions reached directly through `__getattr__` carry argtypes, and `c_char_p` does not accept str:
    this once caused "remove connected device" to raise `argument 2: TypeError: wrong type`.
    """
    import re

    import sdk_loader

    app_path = pathlib.Path(sdk_loader.__file__).with_name("app.py")
    calls = set(re.findall(r"self\.dm\.([A-Za-z_]+)\(", app_path.read_text("utf-8")))
    explicit = set(vars(sdk_loader.DeviceManagerLib))
    missing = sorted(calls - explicit)
    assert not missing, f"app.py 调用了未包装的 C ABI（str 入参会 TypeError）: {missing}"
    print(f"[ok] app.py 设备管理器调用均走显式包装（{len(calls)} 个）")


def test_voice_shared_pure_functions():
    """Shared pure functions: readiness check and translation-text assembly (normal/empty/abnormal input)."""
    from sdk_loader import device_ready_keys, join_translation

    snapshot = {
        "ready": {"product_no": "1031", "mac": "27:52:54:21:11:17"},
        "no_mac": {"product_no": "1031"},
        "no_pno": {"mac": "aa:bb:cc:dd:ee:ff"},
        "empty": {},
        "not_dict": "junk",
    }
    assert device_ready_keys(snapshot) == ["ready"]
    assert device_ready_keys({}) == []
    assert device_ready_keys(None) == []
    assert device_ready_keys(["ready"]) == []

    assert join_translation({"dst": [{"translate_text": "Hello"},
                                     {"translate_text": None},
                                     {"translate_text": " world"},
                                     "junk", {}]}) == "Hello world"
    assert join_translation({"dst": []}) == ""
    assert join_translation({"dst": None}) == ""
    assert join_translation({"dst": "junk"}) == ""
    assert join_translation({}) == ""
    assert join_translation(None) == ""
    assert join_translation("junk") == ""
    print("[ok] 就绪 key / 译文拼接共享纯函数（正常/空/异常）")


def test_voice_convergence_gates():
    """Voice self-test pure functions: -21 is treated as benign convergence; a voice ERROR means the gate fails."""
    from selftest_voice_flow import converge_verdict, flow_gates

    assert converge_verdict(0, -21, [], "") == (True, "stop rc=-21（会话已自然退出）")
    assert converge_verdict(0, 0, [], "") == (True, "stop rc=0（已停止）")
    assert converge_verdict(0, -99, [], "engines gone")[0] is False
    assert converge_verdict(None, 0, ["iat end: x"], "")[0] is False
    assert converge_verdict(0, None, ["iat stop: y"], "")[0] is False

    stats = {
        "flow": "a", "start_rc": 0, "pcm_frames": 1, "pcm_bytes": 2,
        "converged": True, "converged_reason": "stop rc=-21（会话已自然退出）",
        "voice_errors": [], "put_audio_errors": [], "cleanup_errors": [],
    }
    assert all(passed for _, passed, _ in flow_gates(stats))
    assert flow_gates(stats)[0][0].startswith("flow a · iat_start")
    stats["voice_errors"] = [{"code": -31}]
    assert not all(passed for _, passed, _ in flow_gates(stats))
    stats["engine"] = "aiui"
    assert flow_gates(stats)[0][0].startswith("flow a · aiui_start")
    print("[ok] 语音收尾判定与门槛纯函数（-21 良性 / ERROR 失败；引擎标注）")


def test_voice_state_partial_init_is_safe():
    """No-Tk regression: _voice_set_state must not crash even when _pcm_dropped is not yet initialized.

    Background: `__init__` used to call `_voice_set_state()` before all voice state fields were ready,
    causing `python src/app.py` to raise AttributeError on startup (the Tk subclass __getattr__ fallback raised).
    This test uses a no-Tk stub to lock down the "partial initialization is safe" contract.
    """
    import types as _types

    from app import App

    class _VarStub:
        def __init__(self):
            self.value = None

        def set(self, value):
            self.value = value

    stub = _types.SimpleNamespace(
        _voice_state={"引擎": "Idle", "录音": "off", "会话": "-"},
        _voice_available=None,
        _translate_available=None,
        _voice_warnings=lambda: [],
        voice_state_var=_VarStub(),
        # Deliberately omit _pcm_dropped: simulate an early call during __init__
    )
    App._voice_set_state(stub)
    assert stub.voice_state_var.value == "引擎:Idle 录音:off 会话:-"

    stub._pcm_dropped = 3
    App._voice_set_state(stub)
    assert stub.voice_state_var.value.endswith("丢帧:3")
    print("[ok] _voice_set_state 部分初始化安全（无 _pcm_dropped 不崩）")


def test_voice_event_captures_token():
    """No Tk: the voice callback enqueues the user token with the event (int → token, NULL → None)."""
    import queue as _queue
    import types as _types

    from app import App
    from constants import VOICE_EVENT_RESULT

    stub = _types.SimpleNamespace(_voice_events=_queue.Queue())
    App._on_voice_event(stub, VOICE_EVENT_RESULT, b'{"status":0}', 7)
    App._on_voice_event(stub, VOICE_EVENT_RESULT, b'{"status":0}', None)
    App._on_voice_event(stub, VOICE_EVENT_RESULT, b'{"status":0}', 0)
    assert stub._voice_events.get_nowait() == (7, VOICE_EVENT_RESULT, b'{"status":0}')
    assert stub._voice_events.get_nowait() == (None, VOICE_EVENT_RESULT, b'{"status":0}')
    assert stub._voice_events.get_nowait() == (None, VOICE_EVENT_RESULT, b'{"status":0}')
    print("[ok] voice 事件入队携带 token（int / NULL）")


def test_voice_result_translation_trigger():
    """No-Tk regression: segment-by-segment translation is triggered only for non-empty final results with status=1 and only in translation sessions.

    Lesson from real-device testing: before the fix, wrong finish ordering made the final frame go out with status=0, so translation never triggered.
    """
    import itertools
    import queue as _queue
    import types as _types

    from app import App

    with _temp_debug_log():
        cmds = _queue.PriorityQueue()
        finals, interims = [], []
        session = {"token": 7, "addr": "dev-1", "translate": True, "seg_no": 0,
                   "pending_translations": 0, "interim": "", "seen_final": False,
                   "finished": False, "released": False}
        stub = _types.SimpleNamespace(
            _voice_session=session,
            _voice_by_token={7: session},
            _cloud_cmds=cmds,
            _cloud_seq=itertools.count(),
            _lib_log=_queue.Queue(),
            _pcm_dropped=0,
            after=lambda ms, fn: None,
            _voice_set_state=lambda *a, **k: None,
            _voice_set_interim=lambda text, owner=None: interims.append(text),
            _voice_append_final=lambda text, clear_interim=True: finals.append(text),
        )
        stub._queue_cloud_cmd = lambda prio, cmd: App._queue_cloud_cmd(stub, prio, cmd)
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._handle_final = lambda sess, text: App._handle_final(stub, sess, text)
        stub._maybe_clear_voice_session = (
            lambda sess: App._maybe_clear_voice_session(stub, sess))
        stub._clear_voice_session = lambda sess: App._clear_voice_session(stub, sess)

        App._on_voice_result(stub, 7, {"status": 0, "rawText": "你好"})
        assert interims[-1] == "你好" and session["interim"] == "你好"
        assert cmds.empty(), "status=0 只更新临时行，不触发翻译"

        App._on_voice_result(stub, 7, {"status": 1, "rawText": "你好，世界"})
        assert finals == ["你好，世界"]
        assert session["seg_no"] == 1 and session["pending_translations"] == 1
        _prio, _seq, cmd = cmds.get_nowait()
        assert _prio == 1, "翻译任务优先级 = 1"
        assert cmd["op"] == "translate" and cmd["text"] == "你好，世界"
        assert cmd["langs"] == ("auto", "en") and cmd["session"] is session

        App._on_voice_result(stub, 7, {"status": 1, "rawText": ""})
        assert cmds.empty() and session["pending_translations"] == 1, "空终稿不触发翻译"

        session["translate"] = False
        App._on_voice_result(stub, 7, {"status": 1, "rawText": "abc"})
        assert cmds.empty(), "听写会话不触发翻译"

        stub._voice_session = None
        App._on_voice_result(stub, 99, {"status": 1, "rawText": "x"})  # Unknown token: ignore without crashing
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("late-final dropped: closed" in line for line in lines), lines
    print("[ok] voice 结果→翻译触发逻辑（token 路由；status=1 非空 + 翻译会话）")


def test_voice_finish_flow_immediate_stop():
    """No-Tk regression: finish ordering = stop [immediately] after end (aligned with Assistant5 engine_manager).

    Before the fix, the worker slept 2s before stop: the server's final frame arrived first and appeared with status=0,
    breaking the translation chain (observed on a real device). This test locks in the immediacy of end→stop (<1s).
    """
    import itertools
    import queue as _queue
    import threading
    import time as _time
    import types as _types

    from app import App

    with _temp_debug_log():
        calls = []
        cmds = _queue.PriorityQueue()
        ui = _queue.Queue()

        class _Voice:
            def end(self, kind, handle):
                calls.append(("end", handle))
                return 0

            def stop(self, kind, handle):
                calls.append(("stop", handle))
                return 0

            def destroy(self, kind, handle):
                calls.append(("destroy", handle))
                return 0

        session = {"token": 1, "addr": "dev-1", "handle": 1234, "finishing": False,
                   "translate": True, "pending_translations": 0, "finished": False,
                   "seg_no": 0, "interim": "", "seen_final": False, "released": False}
        stub = _types.SimpleNamespace(
            _voice_session=session,
            _voice_by_token={1: session},
            voice=_Voice(),
            _cloud_cmds=cmds,
            _cloud_seq=itertools.count(),
            _cloud_ui=ui,
            _lib_log=_queue.Queue(),
            _voice_io_lock=threading.Lock(),
            _pcm_dropped=0,
            after=lambda ms, fn: None,
            _voice_stop_record_quiet=lambda addr: calls.append(("stop_record", addr)),
            _voice_set_state=lambda *a, **k: None,
        )
        # Reuse the real finish/enqueue methods (depends only on stub.voice / stub._cloud_cmds / stub._cloud_seq).
        stub._voice_finish_engine = lambda sess: App._voice_finish_engine(stub, sess)
        stub._queue_cloud_cmd = lambda prio, cmd: App._queue_cloud_cmd(stub, prio, cmd)
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._release_voice_session = lambda sess: App._release_voice_session(stub, sess)
        stub._maybe_clear_voice_session = (
            lambda sess: App._maybe_clear_voice_session(stub, sess))
        stub._on_voice_deadline = lambda sess: App._on_voice_deadline(stub, sess)
        stub._clear_voice_session = lambda sess: App._clear_voice_session(stub, sess)

        App._voice_stop_flow(stub)
        assert calls[0] == ("stop_record", "dev-1")
        assert ("end", 1234) in calls, "抬起必须先发 end（尾帧标记）"
        assert stub._voice_session is None, "抬起必须立即释放 busy（不等 finished op）"
        assert stub._voice_by_token.get(1) is session and session["released"] is True
        assert session["finished"] is False, "释放时 finished op 尚未到达"
        _prio, _seq, finish_cmd = cmds.queue[0]  # Peek without consuming: leave it for the worker
        assert _prio == 0, "收尾任务优先级 = 0（优先于翻译）"
        assert finish_cmd["op"] == "finish" and finish_cmd["session"] is session

        thread = threading.Thread(target=App._cloud_worker, args=(stub,), daemon=True)
        started = _time.monotonic()
        thread.start()
        finished = None
        deadline = started + 2.0
        while _time.monotonic() < deadline:
            try:
                finished = ui.get(timeout=0.05)
                break
            except _queue.Empty:
                continue
        elapsed = _time.monotonic() - started
        cmds.put((0, 10 ** 9, None))
        thread.join(timeout=1.0)

        assert finished is not None and finished["op"] == "finished"
        assert finished["session"] is session
        assert ("stop", 1234) in calls and ("destroy", 1234) in calls
        assert calls.index(("stop", 1234)) < calls.index(("destroy", 1234))
        assert elapsed < 1.0, f"finish 应立即 stop（不得有 2s 兜底等待），实际 {elapsed:.2f}s"
    print("[ok] voice 收尾时序（end→立即 stop→destroy→finished，<1s）")


def test_voice_finish_routes_aiui_kind():
    """No Tk: aiui session finish end/stop/destroy must carry the aiui kind (must not hard-code iat)."""
    import itertools
    import queue as _queue
    import threading
    import types as _types

    from app import App

    with _temp_debug_log():
        calls = []
        ui = _queue.Queue()
        cmds = _queue.PriorityQueue()

        class _Voice:
            def end(self, kind, handle):
                calls.append(("end", kind, handle))
                return 0

            def stop(self, kind, handle):
                calls.append(("stop", kind, handle))
                return 0

            def destroy(self, kind, handle):
                calls.append(("destroy", kind, handle))
                return 0

        session = {"token": 1, "addr": "dev-1", "engine": "aiui", "handle": 88,
                   "finishing": False, "translate": False, "seg_no": 0,
                   "pending_translations": 0, "finished": False, "seen_final": False,
                   "released": False}
        stub = _types.SimpleNamespace(
            _voice_session=session, _voice_by_token={1: session},
            voice=_Voice(), _cloud_cmds=cmds, _cloud_seq=itertools.count(),
            _cloud_ui=ui, _lib_log=_queue.Queue(), _voice_io_lock=threading.Lock(),
            _pcm_dropped=0, after=lambda ms, fn: None,
            _voice_stop_record_quiet=lambda addr: None,
            _voice_set_state=lambda *a, **k: None,
        )
        stub._queue_cloud_cmd = lambda prio, cmd: App._queue_cloud_cmd(stub, prio, cmd)
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._voice_finish_engine = lambda sess: App._voice_finish_engine(stub, sess)
        stub._release_voice_session = lambda sess: App._release_voice_session(stub, sess)
        stub._maybe_clear_voice_session = (
            lambda sess: App._maybe_clear_voice_session(stub, sess))
        stub._on_voice_deadline = lambda sess: App._on_voice_deadline(stub, sess)
        stub._clear_voice_session = lambda sess: App._clear_voice_session(stub, sess)

        App._voice_stop_flow(stub)
        assert ("end", "aiui", 88) in calls, calls

        thread = threading.Thread(target=App._cloud_worker, args=(stub,), daemon=True)
        thread.start()
        finished = None
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            try:
                finished = ui.get(timeout=0.05)
                break
            except _queue.Empty:
                continue
        cmds.put((0, 10 ** 9, None))
        thread.join(timeout=1.0)
        assert finished is not None and finished["op"] == "finished", finished
        assert ("stop", "aiui", 88) in calls and ("destroy", "aiui", 88) in calls, calls
        assert all(kind == "aiui" for _op, kind, _handle in calls), calls
    print("[ok] aiui 收尾路由（end/stop/destroy 均带 aiui kind）")


def test_voice_finish_prioritized_over_translate():
    """No-Tk regression: finish(0) takes priority in queue order over a translation(1) enqueued earlier.

    In real timing, status=1 is triggered only by stop, and translation tasks are always enqueued after finish (the worker
    must be idle when finishing); this test guards against any queue-order inversion where "translation is enqueued first and finish arrives later" — if queued at the same moment,
    finish (stop) must run first, so stop is not delayed by a translation of 300s magnitude.
    """
    import itertools
    import queue as _queue
    import threading
    import time as _time
    import types as _types

    from app import App

    with _temp_debug_log():
        order = []
        ui = _queue.Queue()
        cmds = _queue.PriorityQueue()
        session = {"addr": "dev-1", "handle": 7}

        class _SlowTranslator:
            def translate_mt(self, text, t_from, t_to):
                order.append("translate-start")
                _time.sleep(0.3)
                order.append("translate-end")
                return 0, {"dst": [{"translate_text": "x"}]}

        class _Voice:
            def stop(self, kind, handle):
                order.append("stop")
                return 0

            def destroy(self, kind, handle):
                order.append("destroy")
                return 0

        stub = _types.SimpleNamespace(
            _cloud_cmds=cmds,
            _cloud_seq=itertools.count(),
            _cloud_ui=ui,
            voice=_Voice(),
            translator=_SlowTranslator(),
            _lib_log=_queue.Queue(),
            _voice_io_lock=threading.Lock(),
            _ai_base_url="http://127.0.0.1:1",  # net pre-check fails fast (no network access)
        )
        stub._queue_cloud_cmd = lambda prio, cmd: App._queue_cloud_cmd(stub, prio, cmd)
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        # Queued at the same moment: translation enqueued first, finish enqueued later → finish must be dequeued first
        stub._queue_cloud_cmd(1, {"op": "translate", "text": "你好", "langs": ("auto", "en"),
                                  "seg": 1, "session": session})
        stub._queue_cloud_cmd(0, {"op": "finish", "handle": 7, "session": session})

        thread = threading.Thread(target=App._cloud_worker, args=(stub,), daemon=True)
        started = _time.monotonic()
        thread.start()
        finished = None
        deadline = started + 1.5
        while _time.monotonic() < deadline:
            try:
                finished = ui.get(timeout=0.05)
                break
            except _queue.Empty:
                continue
        elapsed = _time.monotonic() - started
        # Translation completes afterwards (wait for it to fill in)
        deadline = _time.monotonic() + 2.0
        while _time.monotonic() < deadline and "translate-end" not in order:
            _time.sleep(0.02)
        cmds.put((0, 10 ** 9, None))
        thread.join(timeout=2.0)

        assert order[0] == "stop", f"收尾应先于翻译执行，实际 order={order}"
        assert order.index("stop") < order.index("translate-start")
        assert finished is not None and finished["op"] == "finished"
        assert elapsed < 0.4, f"收尾不应等待翻译（翻译 sleep 0.3s），实际 {elapsed:.2f}s"
        assert "translate-end" in order

        # Async pre-check (daemon thread): wait for its log line (also finishes inside the temp context to prevent pollution).
        deadline = _time.monotonic() + 2.0
        net_line = ""
        while _time.monotonic() < deadline:
            net_lines = [line for line, _tag in list(stub._lib_log.queue)
                         if "[net]" in line]
            if net_lines:
                net_line = net_lines[-1]
                break
            _time.sleep(0.02)
        assert "preflight(async)" in net_line, net_line
    print("[ok] finish 排队优先于翻译（先 stop，后翻译；net 预检异步）")


def test_pcm_written_directly_from_callback():
    """No-Tk regression: PCM is written directly to the voice library on the device dispatch thread, no longer through the main-thread _events queue."""
    import ctypes as _c
    import queue as _queue
    import threading as _threading
    import types as _types

    from app import App
    from constants import EVENT_KEY_DOWN, EVENT_PCM_DATA

    with _temp_debug_log():
        puts = []

        class _Voice:
            def put_audio(self, kind, handle, data):
                puts.append((kind, handle, data))
                return 0

        session = {"addr": "dev-1", "handle": 9, "finishing": False}
        stub = _types.SimpleNamespace(
            _voice_session=session,
            _meeting_session=None,
            voice=_Voice(),
            _pcm_dropped=0,
            _events=_queue.Queue(),
            _lib_log=_queue.Queue(),
            _voice_io_lock=_threading.Lock(),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        buf = (_c.c_uint8 * 4)(1, 2, 3, 4)
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        assert puts == [("iat", 9, b"\x01\x02\x03\x04")], puts
        assert session["frames"] == 1 and session["bytes"] == 4, session
        assert stub._events.empty(), "PCM 不得入主线程 _events 队列"

        session["finishing"] = True
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        assert len(puts) == 1 and stub._pcm_dropped == 1, "收尾窗口内迟到帧不得写入"
        assert session["late_dropped"] == 1, session

        session["finishing"] = False
        session["addr"] = "other"
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        session["addr"] = "dev-1"
        stub.voice = None
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        assert len(puts) == 1 and stub._pcm_dropped == 1, "无 voice / 非语音会话 PCM 零拷贝丢弃"

        class _BadVoice:
            def put_audio(self, kind, handle, data):
                raise RuntimeError("boom")

        stub.voice = _BadVoice()
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        assert stub._pcm_dropped == 2 and session["put_err"] == 1, "put_audio 异常也计入丢帧"
        line, tag = stub._lib_log.get_nowait()
        assert tag == "log_err" and "[error]" in line and "put_audio err" in line, (line, tag)

        stub.voice = None
        stub._voice_session = None
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        assert len(puts) == 1 and stub._pcm_dropped == 2, "无会话 PCM 零拷贝丢弃"

        # Session engine is aiui: PCM must go through aiui.put_audio (kind follows the session, not hard-coded to iat).
        stub._voice_session = session
        stub.voice = _Voice()
        session["engine"] = "aiui"
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        assert puts[-1][0] == "aiui" and len(puts) == 2, puts

        # Meeting session: PCM writes directly to the rtasr dedicated channel (bypassing the _events queue).
        stub._voice_session = None
        meeting = {"addr": "dev-1", "handle": 11, "finishing": False}
        stub._meeting_session = meeting
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        assert puts[-1] == ("rtasr", 11, b"\x01\x02\x03\x04"), puts
        assert stub._pcm_dropped == 2, "会议直写不得计入语音页丢帧"
        meeting["finishing"] = True
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        assert len(puts) == 3 and meeting["late_dropped"] == 1, meeting
        meeting["finishing"] = False
        meeting["addr"] = "other"
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        assert len(puts) == 3, "非本会话 addr 的会议 PCM 丢弃"
        meeting["addr"] = "dev-1"
        # In-flight start (capture opened, session object not ready): drop it and log once.
        stub._meeting_session = None
        stub._meeting_pending_start = True
        stub._meeting_pending_addr = "dev-1"
        stub._meeting_pending_dropped = 0
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        assert len(puts) == 3 and stub._meeting_pending_dropped == 2
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert sum("drop frame before started" in line for line in lines) == 1, lines
        stub._meeting_pending_start = False
        stub._meeting_pending_addr = None
        App._on_event(stub, EVENT_PCM_DATA, buf, 4, b"dev-1", None, None)
        assert len(puts) == 3

        payload = (2).to_bytes(8, "little")
        key_buf = (_c.c_uint8 * 8).from_buffer_copy(payload)
        App._on_event(stub, EVENT_KEY_DOWN, key_buf, 8, b"dev-1", None, None)
        code, addr_s, raw = stub._events.get_nowait()
        assert (code, addr_s, raw) == (EVENT_KEY_DOWN, "dev-1", payload)
        assert stub._events.empty()
    print("[ok] PCM 回调线程直写（收尾/无 voice/错 addr/无会话/异常丢弃/会议 rtasr，非 PCM 仍入队）")


def test_pcm_stats_update_and_rms():
    """PCM level pure functions: silence/known amplitude/negative peak/odd length/accumulation (no Tk)."""
    import struct

    from app import pcm_rms, pcm_stats_update

    assert pcm_rms(0, 0) == 0
    assert pcm_rms(123, 0) == 0

    # Silence: all-zero samples → ss=0 / n=320 / peak=0, rms=0.
    raw = bytes(320 * 2)
    ss, n, peak = pcm_stats_update(0, 0, 0, raw)
    assert (ss, n, peak) == (0, 320, 0), (ss, n, peak)
    assert pcm_rms(ss, n) == 0

    # Known amplitude: all 100 → rms=100, peak=100.
    raw = struct.pack("<320h", *([100] * 320))
    ss, n, peak = pcm_stats_update(0, 0, 0, raw)
    assert (ss, n, peak) == (320 * 100 * 100, 320, 100), (ss, n, peak)
    assert pcm_rms(ss, n) == 100

    # Negative peak uses absolute value: -32768.
    ss, n, peak = pcm_stats_update(0, 0, 0, b"\x00\x80")
    assert (ss, n, peak) == (32768 * 32768, 1, 32768), (ss, n, peak)

    # Odd length: ignore the trailing byte, do not crash.
    ss, n, peak = pcm_stats_update(0, 0, 0, b"\x01\x02\x03")
    assert (ss, n, peak) == (0x0201 ** 2, 1, 0x0201), (ss, n, peak)

    # Accumulation semantics: ss/n are summed, peak takes the maximum.
    ss, n, peak = pcm_stats_update(10, 4, 7, struct.pack("<2h", 3, -5))
    assert (ss, n, peak) == (10 + 9 + 25, 6, 7), (ss, n, peak)
    print("[ok] PCM 电平纯函数（静音/幅度/负峰/奇数长度/累计）")


def test_pcm_energy_text():
    """Energy instrumentation text: rms rounded to integer, windows rendered per window, missing fields do not crash."""
    from app import pcm_energy_text

    assert pcm_energy_text(
        {"pcm_ss": 0, "pcm_n": 0, "pcm_peak": 0, "pcm_windows": []}
    ) == "energy rms=0 peak=0 windows=[]"
    assert pcm_energy_text({}) == "energy rms=0 peak=0 windows=[]"

    text = pcm_energy_text({
        "pcm_ss": 320 * 100 * 100 + 320 * 50 * 50, "pcm_n": 640, "pcm_peak": 300,
        "pcm_windows": [[320 * 100 * 100, 320], [320 * 50 * 50, 320]],
    })
    assert text == "energy rms=79 peak=300 windows=[100,50]", text
    print("[ok] PCM 能量埋点文本（rms 取整 / 逐窗 / 缺字段）")


def test_pcm_callback_energy_and_dump_accumulate():
    """Callback thread: successful frames accumulate ss/n/peak/windows and append the dump; failed frames are not counted."""
    import ctypes as _c
    import queue as _queue
    import struct
    import threading
    import types as _types

    from app import App
    from constants import EVENT_PCM_DATA

    with _temp_debug_log():
        class _Voice:
            def put_audio(self, kind, handle, data):
                return 0

        session = {"addr": "dev-1", "handle": 9, "finishing": False, "frames": 0,
                   "bytes": 0, "put_err": 0, "late_dropped": 0,
                   "pcm_ss": 0, "pcm_n": 0, "pcm_peak": 0, "pcm_windows": [],
                   "dump_frames": []}
        stub = _types.SimpleNamespace(
            _voice_session=session, voice=_Voice(), _pcm_dropped=0,
            _events=_queue.Queue(), _lib_log=_queue.Queue(),
            _voice_io_lock=threading.Lock(),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)

        data = struct.pack("<3h", 100, -200, 300)
        buf = (_c.c_uint8 * len(data)).from_buffer_copy(data)
        App._on_event(stub, EVENT_PCM_DATA, buf, len(data), b"dev-1", None, None)
        assert session["pcm_ss"] == 100 ** 2 + 200 ** 2 + 300 ** 2, session
        assert session["pcm_n"] == 3 and session["pcm_peak"] == 300, session
        assert session["pcm_windows"] == [[100 ** 2 + 200 ** 2 + 300 ** 2, 3]], session
        assert session["dump_frames"] == [data], session

        # Odd length: ignore the trailing byte; the dump keeps the original raw.
        data2 = b"\x0a\x00\xff"
        buf2 = (_c.c_uint8 * len(data2)).from_buffer_copy(data2)
        App._on_event(stub, EVENT_PCM_DATA, buf2, len(data2), b"dev-1", None, None)
        assert session["pcm_n"] == 4 and session["pcm_peak"] == 300, session
        assert session["pcm_windows"][-1][1] == 4, session
        assert session["dump_frames"][-1] == data2, session

        # A new window every 50 frames (push frames up to the window boundary to verify the switch).
        session["frames"] = 50
        buf1 = (_c.c_uint8 * 2).from_buffer_copy(b"\x01\x00")
        App._on_event(stub, EVENT_PCM_DATA, buf1, 2, b"dev-1", None, None)
        assert len(session["pcm_windows"]) == 2, session
        assert session["pcm_windows"][-1] == [1, 1], session

        class _BadVoice:
            def put_audio(self, kind, handle, data):
                return -1

        stub.voice = _BadVoice()
        before = (session["pcm_ss"], session["pcm_n"], session["frames"],
                  len(session["dump_frames"]))
        App._on_event(stub, EVENT_PCM_DATA, buf1, 2, b"dev-1", None, None)
        after = (session["pcm_ss"], session["pcm_n"], session["frames"],
                 len(session["dump_frames"]))
        assert after == before and session["put_err"] == 1, "写失败帧不计入电平/转储"
    print("[ok] PCM 回调累计（能量/窗口/转储；失败帧不计）")


def test_voice_start_dump_env_gating():
    """When UIDEMO_PCM_DUMP=1 the session attaches dump_frames; when not enabled it does not attach; the token is registered before create."""
    import queue as _queue
    import types as _types

    from app import App

    class _Voice:
        def __init__(self):
            self.users = []

        def create(self, kind, config, cb, user=None):
            self.users.append(user)
            return _types.SimpleNamespace(value=7)

        def start(self, kind, handle):
            return 0

        def destroy(self, kind, handle):
            return 0

    class _Dm:
        def start_record(self, handle, addr):
            return 0

    def _make_stub():
        stub = _types.SimpleNamespace(
            dm=_Dm(), voice=_Voice(), handle=1,
            _translate_available=True, _voice_session=None, _pcm_dropped=0,
            _voice_token_seq=0, _voice_by_token={},
            _lib_log=_queue.Queue(),
            _on_voice_event=lambda *a: None,
            _voice_stop_record_quiet=lambda addr: None,
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._voice_set_state = lambda *a, **k: None
        return stub

    with _temp_debug_log():
        with unittest.mock.patch.dict(os.environ, {"UIDEMO_PCM_DUMP": "1"}):
            stub = _make_stub()
            App._voice_start(stub, "dev-1", 1)
            session = stub._voice_session
            assert session["dump_frames"] == [], session
            assert session["pcm_windows"] == [] and session["pcm_n"] == 0, session
            assert session["token"] == 1, session
            assert stub._voice_by_token.get(1) is session, "身份须先于 create 注册"
            assert stub.voice.users == [1], "token 须经 user 透传给 create"

        with unittest.mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("UIDEMO_PCM_DUMP", None)
            stub = _make_stub()
            App._voice_start(stub, "dev-1", 1)
            assert "dump_frames" not in stub._voice_session, stub._voice_session
    print("[ok] 转储开关（env=1 才挂 dump_frames）+ token 注册/透传")


def _start_failure_stub(create_error=None, start_result=0, start_error=None,
                        lang_index=None):
    """Stub for the start-failure rollback case: records create/start/destroy/stop_record and callback ownership.

    When `lang_index` is not None it writes `_voice_lang_index` (dialect index → aiui engine dispatch).
    """
    import functools as _functools
    import queue as _queue
    import types as _types

    from app import App

    class _Voice:
        def __init__(self):
            self.callbacks = {}  # token → callback (mirrors VoiceLib._callbacks ownership)
            self.destroyed = []
            self.destroy_kinds = []
            self._handle_user = {}

        def create(self, kind, config, cb, user=None):
            if create_error is not None:
                raise create_error
            handle = _types.SimpleNamespace(value=7)
            self._handle_user[id(handle)] = user
            self.callbacks[user] = cb
            return handle

        def start(self, kind, handle):
            if start_error is not None:
                raise start_error
            return start_result

        def destroy(self, kind, handle):
            self.destroyed.append(handle)
            self.destroy_kinds.append(kind)
            user = self._handle_user.pop(id(handle), None)
            self.callbacks.pop(user, None)
            return 0

        def last_error(self):
            return "mock last_error"

    class _Dm:
        def __init__(self):
            self.stop_records = []

        def start_record(self, handle, addr):
            return 0

        def stop_record(self, handle, addr):
            self.stop_records.append(addr)
            return 0

    stub = _types.SimpleNamespace(
        _voice_session=None, _voice_by_token={}, _voice_token_seq=0,
        _voice_closed=False, _voice_available=True, _translate_available=True,
        devices={}, dm=_Dm(), voice=_Voice(), handle=1, _pcm_dropped=0,
        _lib_log=_queue.Queue(),
        _on_voice_event=lambda *a: None,
        after=lambda ms, fn: None,
    )
    stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
    stub._queue_cloud_cmd = lambda prio, cmd: App._queue_cloud_cmd(stub, prio, cmd)
    stub._voice_set_state = lambda *a, **k: None
    stub._voice_stop_record_quiet = _functools.partial(App._voice_stop_record_quiet, stub)
    stub._rollback_voice_start = _functools.partial(App._rollback_voice_start, stub)
    if lang_index is not None:
        stub._voice_lang_index = lang_index
    return stub, stub.voice, stub.dm


def test_voice_start_rollback_on_create_error():
    """No-Tk regression: create exception rollback: token unregistered, no busy, recording stopped, no leftover callbacks."""
    from app import App

    with _temp_debug_log():
        stub, voice, dm = _start_failure_stub(create_error=RuntimeError("create boom"))
        App._voice_start(stub, "dev-1", 1)
        assert stub._voice_session is None
        assert stub._voice_by_token == {}, stub._voice_by_token
        assert voice.destroyed == [], "create 失败无 handle 可销毁"
        assert voice.callbacks == {}, "失败不得残留回调引用"
        assert dm.stop_records == ["dev-1"], dm.stop_records
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("start failed stage=iat.create" in line for line in lines), lines
    print("[ok] start 回滚：create 异常")


def test_voice_start_rollback_on_start_rc():
    """No-Tk regression: start returns non-zero rollback: token unregistered, destroy + recording stopped, no leftover callbacks."""
    from app import App

    with _temp_debug_log():
        stub, voice, dm = _start_failure_stub(start_result=-21)
        App._voice_start(stub, "dev-1", 1)
        assert stub._voice_session is None
        assert stub._voice_by_token == {}, stub._voice_by_token
        assert len(voice.destroyed) == 1 and voice.destroyed[0].value == 7
        assert voice.callbacks == {}, "destroy 后不得残留回调引用"
        assert dm.stop_records == ["dev-1"], dm.stop_records
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("start failed stage=iat.start rc=-21" in line for line in lines), lines
    print("[ok] start 回滚：iat.start 返回非 0")


def test_voice_start_rollback_on_start_error():
    """No-Tk regression: start raises exception rollback: token unregistered, destroy + recording stopped, no busy/callback leftovers."""
    from app import App

    with _temp_debug_log():
        stub, voice, dm = _start_failure_stub(start_error=RuntimeError("start boom"))
        App._voice_start(stub, "dev-1", 1)
        assert stub._voice_session is None
        assert stub._voice_by_token == {}, stub._voice_by_token
        assert len(voice.destroyed) == 1, voice.destroyed
        assert voice.callbacks == {}, "destroy 后不得残留回调引用"
        assert dm.stop_records == ["dev-1"], dm.stop_records
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("start failed stage=iat.start" in line and "start boom" in line
                   for line in lines), lines
    print("[ok] start 回滚：iat.start 抛异常")


def test_voice_start_rollback_aiui_engine():
    """No-Tk regression: dialect index session failure rollback dispatches per aiui (must not hardcode iat).

    create exception: no handle, so no destroy; the stage log is aiui.create;
    start failure: aiui.destroy must be called when destroying.
    """
    from app import App

    with _temp_debug_log():
        stub, voice, dm = _start_failure_stub(
            create_error=RuntimeError("create boom"), lang_index=22)
        App._voice_start(stub, "dev-1", 1)
        assert stub._voice_session is None
        assert stub._voice_by_token == {}, stub._voice_by_token
        assert voice.destroyed == [], "create 失败无 handle 可销毁"
        assert dm.stop_records == ["dev-1"], dm.stop_records
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("start failed stage=aiui.create" in line for line in lines), lines

    with _temp_debug_log():
        stub, voice, dm = _start_failure_stub(start_result=-21, lang_index=22)
        App._voice_start(stub, "dev-1", 1)
        assert stub._voice_session is None
        assert voice.destroy_kinds == ["aiui"], voice.destroy_kinds
        assert len(voice.destroyed) == 1 and voice.destroyed[0].value == 7
        assert dm.stop_records == ["dev-1"], dm.stop_records
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("start failed stage=aiui.start rc=-21" in line for line in lines), lines
    print("[ok] start 回滚：aiui 派发（create 不 destroy / start 失败 aiui.destroy）")


def test_voice_language_selected_updates_index():
    """No Tk: the recognition language dropdown callback looks up the table entry by name, updates _voice_lang_index, and logs."""
    import queue as _queue
    import types as _types

    from app import App

    def _run(name):
        stub = _types.SimpleNamespace(
            voice_lang_var=_types.SimpleNamespace(get=lambda: name),
            _voice_lang_index=0, _lib_log=_queue.Queue())
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        App._on_voice_language_selected(stub)
        return stub

    stub = _run("客家话")
    assert stub._voice_lang_index == 22, stub._voice_lang_index
    lines = [line for line, _tag in list(stub._lib_log.queue)]
    assert any("language=客家话 engine=aiui index=22" in line for line in lines), lines

    stub = _run("不存在的语言")
    assert stub._voice_lang_index == 0, "未知名称回落普通话"
    print("[ok] 识别语言下拉回调（名称→index；未知回落普通话）")


def test_pcm_dump_wav_write_and_single_shot():
    """Dump WAV: 16k/mono/16bit, frame count matches, odd trailing byte ignored, second call does not rewrite."""
    import queue as _queue
    import struct
    import threading
    import types as _types
    import wave as _wave

    from app import App

    with _temp_debug_log() as log_file:
        frames = [struct.pack("<320h", *([100] * 320)) for _ in range(3)]
        frames.append(b"\x01\x02\x03")  # Odd trailing byte: should be truncated to 961 frames on write
        session = {"dump_frames": list(frames), "dump_bytes": 1923}
        stub = _types.SimpleNamespace(_voice_io_lock=threading.Lock(),
                                      _lib_log=_queue.Queue())
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)

        App._finish_pcm_dump(stub, session)
        assert session.get("dump_frames") is None, "写出后必须弹出防重复落盘"
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        dumps = [line for line in lines if "dump=" in line]
        assert len(dumps) == 1, lines
        path = pathlib.Path(dumps[0].split("dump=", 1)[1])
        assert path.is_absolute() and path.parent == log_file.parent, path
        # Windows safe: no colon, `pcm_YYYYmmdd_HHMMSS_mmm.wav`.
        assert ":" not in path.name, path.name
        import re as _re
        assert _re.fullmatch(r"pcm_\d{8}_\d{6}_\d{3}\.wav", path.name), path.name

        with _wave.open(str(path), "rb") as wav:
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (
                1, 2, 16000), (wav.getnchannels(), wav.getsampwidth(), wav.getframerate())
            assert wav.getnframes() == 961, wav.getnframes()
            assert wav.readframes(961) == b"".join(frames)[:1922]

        App._finish_pcm_dump(stub, session)  # Already popped: no second file is produced
        assert len(list(log_file.parent.glob("pcm_*.wav"))) == 1
    print("[ok] PCM 转储 WAV（16k/mono/16bit；帧数一致；单次落盘）")


def test_pcm_dump_prune_keeps_newest():
    """Dump cleanup: by mtime keep only the most recent keep pcm_*.wav files (parameterized)."""
    import os as _os

    from app import PCM_DUMP_KEEP, prune_pcm_dumps

    assert PCM_DUMP_KEEP == 20, PCM_DUMP_KEEP
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        for i in range(5):
            path = root / f"pcm_20261010_160000_00{i}.wav"
            path.write_bytes(b"x")
            stamp = 1_700_000_000 + i
            _os.utime(path, (stamp, stamp))
        (root / "voice_debug.log").write_bytes(b"keep")
        prune_pcm_dumps(root, keep=2)
        remaining = sorted(p.name for p in root.glob("pcm_*.wav"))
        assert remaining == ["pcm_20261010_160000_003.wav",
                             "pcm_20261010_160000_004.wav"], remaining
        assert (root / "voice_debug.log").exists(), "非 pcm_*.wav 不得删除"
    print("[ok] PCM 转储清理（mtime 最旧优先，参数化 keep）")


def test_pcm_dump_cap_truncation():
    """Dump byte cap: once exceeded, stop appending and set dump_truncated; the energy line carries the marker."""
    import ctypes as _c
    import queue as _queue
    import struct
    import threading
    import types as _types

    import app as app_module

    from app import App, pcm_energy_text
    from constants import EVENT_PCM_DATA

    with _temp_debug_log():
        class _Voice:
            def put_audio(self, kind, handle, data):
                return 0

        session = {"addr": "dev-1", "handle": 9, "finishing": False, "frames": 0,
                   "bytes": 0, "put_err": 0, "late_dropped": 0,
                   "pcm_ss": 0, "pcm_n": 0, "pcm_peak": 0, "pcm_windows": [],
                   "dump_frames": [], "dump_bytes": 0}
        stub = _types.SimpleNamespace(
            _voice_session=session, voice=_Voice(), _pcm_dropped=0,
            _events=_queue.Queue(), _lib_log=_queue.Queue(),
            _voice_io_lock=threading.Lock(),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)

        data = struct.pack("<3h", 1, 2, 3)  # 6 bytes/frame
        buf = (_c.c_uint8 * len(data)).from_buffer_copy(data)
        with unittest.mock.patch.object(app_module, "PCM_DUMP_MAX_BYTES", 10):
            App._on_event(stub, EVENT_PCM_DATA, buf, len(data), b"dev-1", None, None)
            assert session["dump_frames"] == [data] and session["dump_bytes"] == 6, session
            assert not session.get("dump_truncated"), "未超限不得截断"
            App._on_event(stub, EVENT_PCM_DATA, buf, len(data), b"dev-1", None, None)  # 6+6 > 10
            assert session.get("dump_truncated") is True, session
            assert session["dump_frames"] == [data] and session["dump_bytes"] == 6, session
            App._on_event(stub, EVENT_PCM_DATA, buf, len(data), b"dev-1", None, None)
            assert session["dump_frames"] == [data] and session["dump_bytes"] == 6, "截断后不得继续 append"

        stats = App._snapshot_pcm_stats(stub, session)
        assert " dump=truncated" in pcm_energy_text(stats), pcm_energy_text(stats)
        stats["dump_truncated"] = False
        assert "dump=" not in pcm_energy_text(stats), "正常转储不得出现标记"
    print("[ok] 转储字节上限（超限截断 + energy 行 dump=truncated 标记）")


def test_pcm_windows_cap_truncation():
    """Window cap 120: on overflow drop the oldest and set windows_truncated; the energy line carries ` windows+`."""
    import ctypes as _c
    import queue as _queue
    import struct
    import threading
    import types as _types

    import app as app_module

    from app import App, PCM_WINDOW_MAX, pcm_energy_text
    from constants import EVENT_PCM_DATA

    assert PCM_WINDOW_MAX == 120, PCM_WINDOW_MAX
    with _temp_debug_log():
        class _Voice:
            def put_audio(self, kind, handle, data):
                return 0

        session = {"addr": "dev-1", "handle": 9, "finishing": False, "frames": 0,
                   "bytes": 0, "put_err": 0, "late_dropped": 0,
                   "pcm_ss": 0, "pcm_n": 0, "pcm_peak": 0, "pcm_windows": []}
        stub = _types.SimpleNamespace(
            _voice_session=session, voice=_Voice(), _pcm_dropped=0,
            _events=_queue.Queue(), _lib_log=_queue.Queue(),
            _voice_io_lock=threading.Lock(),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)

        with unittest.mock.patch.object(app_module, "PCM_WINDOW_FRAMES", 1):
            for i in range(120):  # One window per frame; the sample value of frame i = i+1
                data = struct.pack("<h", i + 1)
                buf = (_c.c_uint8 * len(data)).from_buffer_copy(data)
                App._on_event(stub, EVENT_PCM_DATA, buf, len(data), b"dev-1", None, None)
            assert len(session["pcm_windows"]) == 120, len(session["pcm_windows"])
            assert not session.get("windows_truncated"), "未超限不得标记"
            data = struct.pack("<h", 121)
            buf = (_c.c_uint8 * len(data)).from_buffer_copy(data)
            App._on_event(stub, EVENT_PCM_DATA, buf, len(data), b"dev-1", None, None)

        assert session["windows_truncated"] is True, session
        assert len(session["pcm_windows"]) == 120, len(session["pcm_windows"])
        assert session["pcm_windows"][0] == [4, 1], session["pcm_windows"][0]
        assert session["pcm_windows"][-1] == [121 ** 2, 1], session["pcm_windows"][-1]
        text = pcm_energy_text(App._snapshot_pcm_stats(stub, session))
        assert text.count(",") == 119 and " windows+" in text, text
    print("[ok] 窗口上限 120（丢最旧 + energy 行 windows+ 标记）")


def test_snapshot_pcm_stats_locked():
    """Energy snapshot: one-shot copy under the lock (deep copy of windows); rendering outside the lock is unaffected by later appends."""
    import types as _types

    from app import App

    class _LockProbe:
        def __init__(self):
            self.entries = 0
            self.depth = 0

        def __enter__(self):
            self.entries += 1
            self.depth += 1
            return self

        def __exit__(self, *exc):
            self.depth -= 1
            return False

    session = {"pcm_ss": 123, "pcm_n": 4, "pcm_peak": 9,
               "pcm_windows": [[100, 2], [23, 2]],
               "dump_bytes": 6, "dump_truncated": True,
               "windows_truncated": True}
    probe = _LockProbe()
    stub = _types.SimpleNamespace(_voice_io_lock=probe)
    snap = App._snapshot_pcm_stats(stub, session)
    assert probe.entries == 1 and probe.depth == 0, "快照必须持 _voice_io_lock 且已释放"
    assert snap == {"pcm_ss": 123, "pcm_n": 4, "pcm_peak": 9,
                    "pcm_windows": [[100, 2], [23, 2]],
                    "dump_bytes": 6, "dump_truncated": True,
                    "windows_truncated": True}, snap
    session["pcm_windows"][0][0] = 999  # The callback keeps accumulating after the snapshot
    session["pcm_ss"] = 999
    assert snap["pcm_windows"][0][0] == 100 and snap["pcm_ss"] == 123, "窗口必须深拷贝"
    print("[ok] 能量快照持锁 + 深拷贝（锁外渲染不受后续追加影响）")


def test_pcm_energy_logged_on_finish():
    """finished log point: append the energy line and write to disk on the main thread; only mark/schedule cleanup, the status line returns to Idle when the timer fires."""
    import queue as _queue
    import struct
    import threading
    import types as _types
    import wave as _wave

    from app import App

    with _temp_debug_log() as log_file:
        payload = struct.pack("<320h", *([100] * 320))
        session = {"token": 1, "released": False, "seen_final": False,
                   "finished": False, "pending_translations": 0, "seg_no": 1,
                   "recent_deadline": 0.0,
                   "pcm_ss": 320 * 100 * 100, "pcm_n": 320, "pcm_peak": 100,
                   "pcm_windows": [[320 * 100 * 100, 320]],
                   "dump_frames": [payload], "dump_bytes": len(payload)}
        ui = _queue.Queue()
        ui.put({"op": "finished", "session": session})
        after_calls = []
        states = []
        stub = _types.SimpleNamespace(
            _cloud_ui=ui, _voice_session=session, _voice_by_token={1: session},
            _voice_io_lock=threading.Lock(),
            _lib_log=_queue.Queue(), _pcm_dropped=2,
            after=lambda ms, fn: after_calls.append((ms, fn)),
            _voice_set_state=lambda *a, **k: states.append(k),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._finish_pcm_dump = lambda sess: App._finish_pcm_dump(stub, sess)
        stub._snapshot_pcm_stats = lambda sess: App._snapshot_pcm_stats(stub, sess)
        stub._maybe_clear_voice_session = (
            lambda sess: App._maybe_clear_voice_session(stub, sess))
        stub._on_voice_deadline = lambda sess: App._on_voice_deadline(stub, sess)
        stub._clear_voice_session = lambda sess: App._clear_voice_session(stub, sess)
        stub._release_voice_session = lambda sess: App._release_voice_session(stub, sess)

        App._drain_cloud_ui(stub)
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("energy rms=100 peak=100 windows=[100]" in line for line in lines), lines
        assert any("frames=0 bytes=0" in line for line in lines), lines
        dumps = [line for line in lines if "dump=" in line]
        assert len(dumps) == 1, lines
        path = pathlib.Path(dumps[0].split("dump=", 1)[1])
        with _wave.open(str(path), "rb") as wav:
            assert wav.getnframes() == 320
        assert session["finished"] is True
        assert session["released"] is True, "未松手直投 finished 也必须释放 busy"
        assert stub._voice_session is None
        assert stub._voice_by_token.get(1) is session, "宽限内保留会话身份"
        assert session["recent_deadline"] > time.monotonic(), session
        assert states == [], "宽限未到不得提前回 Idle（状态行保持收尾中）"
        assert after_calls and after_calls[-1][0] > 0, "宽限未到：安排到点清理"
        assert stub._pcm_dropped == 2, "宽限内不得提前清丢帧计数"

        # Timer callback (no new session): clear identity, restore the dropped-frame count and the Idle status line.
        _delay_ms, callback = after_calls[-1]
        callback()
        assert 1 not in stub._voice_by_token, "到点必须清会话身份"
        assert stub._pcm_dropped == 0, "清理恢复丢帧计数"
        assert states[-1] == {"引擎": "Idle", "录音": "off", "会话": "-"}, states
    print(f"[ok] finished 落能量行 + WAV 转储 + 会话身份到点清理"
          f"（_drain_cloud_ui, {log_file.name} 所在临时目录）")


def test_pcm_energy_logged_on_abort():
    """abort log point (disconnect fallback): append the energy line and write the dump to disk."""
    import itertools
    import queue as _queue
    import struct
    import threading
    import types as _types

    from app import App

    with _temp_debug_log():
        payload = struct.pack("<320h", *([100] * 320))
        session = {"token": 1, "addr": "dev-1", "handle": 5, "finishing": False,
                   "finished": False, "released": False, "seen_final": False,
                   "pending_translations": 0,
                   "pcm_ss": 320 * 100 * 100, "pcm_n": 320, "pcm_peak": 100,
                   "pcm_windows": [[320 * 100 * 100, 320]],
                   "dump_frames": [payload], "dump_bytes": len(payload)}

        class _Voice:
            def end(self, kind, handle):
                return 0

        stub = _types.SimpleNamespace(
            _voice_session=session, _voice_by_token={1: session},
            voice=_Voice(),
            _cloud_cmds=_queue.PriorityQueue(), _cloud_seq=itertools.count(),
            _lib_log=_queue.Queue(), _voice_io_lock=threading.Lock(),
            _pcm_dropped=0,
            after=lambda ms, fn: None,
            _voice_set_state=lambda *a, **k: None,
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._queue_cloud_cmd = lambda prio, cmd: App._queue_cloud_cmd(stub, prio, cmd)
        stub._voice_finish_engine = lambda sess: App._voice_finish_engine(stub, sess)
        stub._finish_pcm_dump = lambda sess: App._finish_pcm_dump(stub, sess)
        stub._snapshot_pcm_stats = lambda sess: App._snapshot_pcm_stats(stub, sess)
        stub._release_voice_session = lambda sess: App._release_voice_session(stub, sess)
        stub._maybe_clear_voice_session = (
            lambda sess: App._maybe_clear_voice_session(stub, sess))
        stub._on_voice_deadline = lambda sess: App._on_voice_deadline(stub, sess)
        stub._clear_voice_session = lambda sess: App._clear_voice_session(stub, sess)

        App._voice_abort_flow(stub, "设备断开，会话终止")
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("energy rms=100 peak=100 windows=[100]" in line for line in lines), lines
        assert any("dump=" in line for line in lines), lines
        assert session["finishing"] is True
        assert stub._voice_session is None, "掉线也必须立即释放 busy"
        assert stub._voice_by_token.get(1) is session and session["released"] is True
    print("[ok] abort 落能量行 + WAV 转储（掉线兜底）")


def test_abort_end_exception_keeps_session():
    """No-Tk regression: on abort, an exception from end does not release busy (aligned with stop_flow; wait for finished to release it as a fallback)."""
    import itertools
    import queue as _queue
    import threading
    import types as _types

    from app import App

    with _temp_debug_log():
        session = {"token": 1, "addr": "dev-1", "handle": 5, "finishing": False,
                   "finished": False, "released": False, "seen_final": False,
                   "translate": False, "seg_no": 0, "pending_translations": 0,
                   "interim": ""}
        states = []
        ui = _queue.Queue()

        class _Voice:
            def end(self, kind, handle):
                raise RuntimeError("end failed")

        stub = _types.SimpleNamespace(
            _voice_session=session, _voice_by_token={1: session},
            voice=_Voice(), _cloud_cmds=_queue.PriorityQueue(),
            _cloud_seq=itertools.count(), _cloud_ui=ui,
            _lib_log=_queue.Queue(), _voice_io_lock=threading.Lock(),
            _pcm_dropped=0, after=lambda ms, fn: None,
            _voice_set_state=lambda *a, **k: states.append((a, k)),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._queue_cloud_cmd = lambda prio, cmd: App._queue_cloud_cmd(stub, prio, cmd)
        stub._voice_finish_engine = lambda sess: App._voice_finish_engine(stub, sess)
        stub._finish_pcm_dump = lambda sess: App._finish_pcm_dump(stub, sess)
        stub._snapshot_pcm_stats = lambda sess: App._snapshot_pcm_stats(stub, sess)
        stub._release_voice_session = lambda sess: App._release_voice_session(stub, sess)
        stub._maybe_clear_voice_session = (
            lambda sess: App._maybe_clear_voice_session(stub, sess))
        stub._on_voice_deadline = lambda sess: App._on_voice_deadline(stub, sess)
        stub._clear_voice_session = lambda sess: App._clear_voice_session(stub, sess)

        App._voice_abort_flow(stub, "设备断开，会话终止")
        assert stub._voice_session is session, "end 异常不得释放 busy"
        assert session["finishing"] is True and not session.get("released"), session
        assert any("end 异常" in str(item) for item in states), states

        # The worker's finished fallback: the main thread releases by identity and finishes up.
        ui.put({"op": "finished", "session": session})
        App._drain_cloud_ui(stub)
        assert session["finished"] is True and session["released"] is True
        assert stub._voice_session is None
        assert stub._voice_by_token.get(1) is session
    print("[ok] abort end 异常不释放 busy（finished 兜底释放）")


def test_lib_log_format_and_trim():
    """Pure functions for library log line formatting (timestamp/single-line/truncation) and line-count trimming (no Tk)."""
    import re as _re

    from app import format_lib_log_line, trim_log_lines

    line = format_lib_log_line(1730000000.123, "voice", '{"action":"log","level":"INFO"}')
    assert _re.match(r"^\[\d{2}:\d{2}:\d{2}\.\d{3}\] \[voice\] ", line), line
    assert line.endswith('{"action":"log","level":"INFO"}'), line

    line = format_lib_log_line(1730000000.0, "api", "a\nb\r")
    assert line.endswith("a\\nb\\r"), line

    line = format_lib_log_line(1730000000.0, "mt", "x" * 600, limit=10)
    assert line.endswith("x" * 10 + "…"), line

    assert trim_log_lines(501, 500) == 1
    assert trim_log_lines(500, 500) == 0
    assert trim_log_lines(3, 500) == 0
    print("[ok] 库日志格式化（时间戳/单行化/截断）与行数裁剪")


def test_debug_log_append_and_rotate():
    """Debug log: appended content is correct; the rotation name is derived from LOG_FILE (without hardcoding the extension)."""
    from app import append_debug_log

    with _temp_debug_log(max_bytes=10, filename="tmp_custom.log") as log_file:
        assert log_file.name == "tmp_custom.log"
        append_debug_log("hello")
        append_debug_log("world!")
        assert log_file.read_text("utf-8") == "hello\nworld!\n"
        rotated = log_file.parent / "tmp_custom.log.1"
        assert not rotated.exists(), "未超上限不得轮转"
        append_debug_log("x")  # 13 bytes > 10 → rotate first, then append
        assert rotated.read_text("utf-8") == "hello\nworld!\n"
        assert log_file.read_text("utf-8") == "x\n"
        assert not (log_file.parent / "voice_debug.log.1").exists(), "轮转名必须派生自 LOG_FILE"
    print("[ok] 调试日志追加与轮转名派生（tmp_custom.log.1）")


def test_clear_source_log_marker():
    """Clearing the UI log first writes a [cleared] marker to the file (common entry point, no-Tk stub)."""
    import types as _types

    from app import App

    with _temp_debug_log() as log_file:
        # No log widget: only write the marker (common entry point shared by the api/tts/rtasr sources).
        App._clear_source_log(_types.SimpleNamespace(), "api")
        assert "[cleared]" in log_file.read_text("utf-8")
    print("[ok] 清空日志落盘 [cleared] 标记")


def test_voice_chain_debug_lines():
    """No Tk: structured instrumentation for final-frame decision/translation enqueue (enqueue / skip-empty / skip-notranslate)."""
    import itertools
    import queue as _queue
    import types as _types

    from app import App

    def run(msg, translate=True, token=1, known=True):
        session = {"token": token, "addr": "dev-1", "translate": translate, "seg_no": 0,
                   "pending_translations": 0, "interim": "", "seen_final": False,
                   "finished": False, "released": False}
        stub = _types.SimpleNamespace(
            _voice_session=session if known else None,
            _voice_by_token={token: session} if known else {},
            _cloud_cmds=_queue.PriorityQueue(),
            _cloud_seq=itertools.count(),
            _lib_log=_queue.Queue(),
            _pcm_dropped=0,
            after=lambda ms, fn: None,
            _voice_set_state=lambda *a, **k: None,
            _voice_set_interim=lambda text, owner=None: None,
            _voice_append_final=lambda text, clear_interim=True: None,
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._queue_cloud_cmd = lambda prio, cmd: App._queue_cloud_cmd(stub, prio, cmd)
        stub._handle_final = lambda sess, text: App._handle_final(stub, sess, text)
        stub._maybe_clear_voice_session = (
            lambda sess: App._maybe_clear_voice_session(stub, sess))
        stub._clear_voice_session = lambda sess: App._clear_voice_session(stub, sess)
        App._on_voice_result(stub, token, msg)
        return [line for line, _tag in list(stub._lib_log.queue)], stub._cloud_cmds

    with _temp_debug_log() as log_file:
        lines, cmds = run({"status": 1, "rawText": "你好"})
        assert any("[final]" in line and "decision=enqueue" in line for line in lines), lines
        assert any("[mt]" in line and "enqueue seg=1" in line for line in lines), lines
        _prio, _seq, cmd = cmds.get_nowait()
        assert cmd["op"] == "translate" and cmd["seg"] == 1 and "enq_ts" in cmd, cmd
        disk = log_file.read_text("utf-8")
        assert "decision=enqueue" in disk and "enqueue seg=1" in disk, disk

        lines, cmds = run({"status": 1, "rawText": "abc"}, translate=False)
        assert any("decision=skip-notranslate" in line for line in lines), lines
        assert cmds.empty(), "听写会话不入翻译队列"

        lines, cmds = run({"status": 1, "rawText": ""})
        assert any("decision=skip-empty" in line for line in lines), lines
        assert cmds.empty(), "空终稿不入翻译队列"

        lines, cmds = run({"status": 1, "rawText": "迟到"}, known=False)
        assert any("late-final dropped: closed" in line for line in lines), lines
        assert cmds.empty(), "未知 token 终帧丢弃"
    print("[ok] 链路埋点行（final 决策 / mt 入队含 enq_ts / 未知 token 丢弃）")


def test_voice_error_status_line_routing():
    """No Tk: an ERROR event writes the status line only for active (or unknown with no active); released sessions / another session's active are left untouched."""
    import queue as _queue
    import types as _types

    from app import App
    from constants import VOICE_EVENT_ERROR

    def _stub(sessions, active):
        states, rows = [], []
        stub = _types.SimpleNamespace(
            _voice_events=_queue.Queue(), _voice_by_token=dict(sessions),
            _voice_session=active, _lib_log=_queue.Queue(),
            _voice_set_state=lambda *a, **k: states.append((a, k)),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._append_event = lambda code, addr, raw: rows.append((code, addr))
        stub._trim_event_rows = lambda: None
        return stub, states, rows

    with _temp_debug_log():
        active = {"token": 1, "addr": "dev-1"}
        released = {"token": 2, "addr": "dev-2"}
        stub, states, rows = _stub({1: active, 2: released}, active)

        stub._voice_events.put((1, VOICE_EVENT_ERROR, b'{"data":"boom"}'))
        App._drain_voice_events(stub)
        assert states and "引擎错误" in str(states[-1]), states
        assert rows[-1] == (VOICE_EVENT_ERROR, "dev-1"), rows

        states.clear()
        stub._voice_events.put((2, VOICE_EVENT_ERROR, b'{"data":"late"}'))
        App._drain_voice_events(stub)
        assert states == [], "已释放会话错误不得覆盖状态行"
        assert rows[-1] == (VOICE_EVENT_ERROR, "dev-2"), "事件面板仍按 token 归因"

        states.clear()
        stub._voice_events.put((99, VOICE_EVENT_ERROR, b'{"data":"ghost"}'))
        App._drain_voice_events(stub)
        assert states == [], "有 active 时未知 token 不得覆盖状态行"
        assert rows[-1] == (VOICE_EVENT_ERROR, ""), rows

        # Unknown token with no active: keep the status line update (no session can override it).
        idle, idle_states, _idle_rows = _stub({}, None)
        idle._voice_events.put((99, VOICE_EVENT_ERROR, b'{"data":"ghost"}'))
        App._drain_voice_events(idle)
        assert idle_states and "引擎错误" in str(idle_states[-1]), idle_states
    print("[ok] ERROR 事件状态行路由（active / 已释放 / 未知；事件面板按 token 归因）")


def _token_session(token, translate=True, seen_final=False, pending=0,
                   released=True, finished=False, deadline_delta=1.0, addr=None):
    """Minimal state of a registered session (token identity)."""
    from constants import LATE_FINAL_GRACE_SECS

    return {
        "token": token, "addr": addr or f"dev-{token}", "translate": translate,
        "seg_no": 0, "pending_translations": pending, "interim": "",
        "finished": finished, "seen_final": seen_final, "released": released,
        "recent_deadline": time.monotonic() + LATE_FINAL_GRACE_SECS * deadline_delta,
    }


def _routing_stub(sessions, active=None, after_calls=None):
    """No-Tk stub: minimal state and render records needed for token routing."""
    import itertools as _itertools
    import queue as _queue
    import types as _types

    from app import App

    finals, interims, states = [], [], []
    stub = _types.SimpleNamespace(
        _voice_session=active,
        _voice_by_token=dict(sessions),
        _voice_interim_owner=None,
        _cloud_cmds=_queue.PriorityQueue(),
        _cloud_seq=_itertools.count(),
        _lib_log=_queue.Queue(),
        _pcm_dropped=0,
        after=(lambda ms, fn: after_calls.append((ms, fn))
               if after_calls is not None else None),
        _voice_append_final=lambda text, clear_interim=True: finals.append(text),
        _voice_set_state=lambda *a, **k: states.append((a, k)),
    )

    def _set_interim(text, owner=None):
        stub._voice_interim_owner = owner if text else None
        interims.append(text)

    stub._voice_set_interim = _set_interim
    stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
    stub._queue_cloud_cmd = lambda prio, cmd: App._queue_cloud_cmd(stub, prio, cmd)
    stub._handle_final = lambda sess, text: App._handle_final(stub, sess, text)
    stub._maybe_clear_voice_session = (
        lambda sess: App._maybe_clear_voice_session(stub, sess))
    stub._on_voice_deadline = lambda sess: App._on_voice_deadline(stub, sess)
    stub._clear_voice_session = lambda sess: App._clear_voice_session(stub, sess)
    return stub, finals, interims


def test_released_final_routes_to_owner():
    """No-Tk regression: a late final for a released session goes straight through by token: recognition finalized + translation enqueued."""
    from app import App

    with _temp_debug_log():
        a = _token_session(11)
        stub, finals, _interims = _routing_stub({11: a})
        App._on_voice_result(stub, 11, {"status": 1, "rawText": "晚到文本"})
        assert finals == ["晚到文本"], finals
        assert a["seen_final"] is True and a["seg_no"] == 1, a
        assert a["pending_translations"] == 1, a
        _prio, _seq, cmd = stub._cloud_cmds.get_nowait()
        assert _prio == 1 and cmd["op"] == "translate", cmd
        assert cmd["session"] is a and cmd["text"] == "晚到文本", cmd
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("decision=enqueue" in line for line in lines), lines
        assert not any("late-final dropped" in line for line in lines), lines
    print("[ok] 释放后晚到 final 按 token 归位（定稿 + 翻译入队）")


def test_late_final_unknown_token_dropped():
    """No-Tk regression: unknown token (session already cleaned up) → late-final dropped: closed; status=0 is ignored."""
    from app import App

    with _temp_debug_log():
        stub, finals, _interims = _routing_stub({})
        App._on_voice_result(stub, 42, {"status": 0, "rawText": "x"})
        App._on_voice_result(stub, 42, {"status": 1, "rawText": "迟到"})
        assert finals == []
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("late-final dropped: closed" in line for line in lines), lines
    print("[ok] 未知 token 丢弃（late-final dropped: closed；status=0 静默忽略）")


def test_cleaned_identity_late_final_dropped_closed():
    """No-Tk end-to-end: after the grace timer clears identity, a final with the same token → late-final dropped: closed."""
    from app import App

    with _temp_debug_log():
        after_calls = []
        a = _token_session(5, seen_final=False, deadline_delta=0.05)
        stub, finals, _interims = _routing_stub({5: a}, after_calls=after_calls)
        App._maybe_clear_voice_session(stub, a)
        assert after_calls, "宽限未到：须调度到点清理"
        _delay_ms, callback = after_calls[-1]
        callback()
        assert 5 not in stub._voice_by_token, "到点必须清理身份"

        App._on_voice_result(stub, 5, {"status": 1, "rawText": "真正的迟到"})
        assert finals == [] and a["seg_no"] == 0, (finals, a)
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("late-final dropped: closed" in line for line in lines), lines
    print("[ok] 宽限到点清理后同 token final → dropped: closed（端到端）")


def test_released_final_routes_owner_with_active_other():
    """No-Tk regression: when B is active and already has an interim, A's late final is still attributed to A (the case the old heuristic misattributed)."""
    from app import App

    with _temp_debug_log():
        a = _token_session(1)
        b = _token_session(2, translate=False, released=False)
        stub, _finals, interims = _routing_stub({1: a, 2: b}, active=b)
        appended = []
        stub._voice_append_final = (
            lambda text, clear_interim=True: appended.append((text, clear_interim)))
        App._on_voice_result(stub, 2, {"status": 0, "rawText": "B 临时"})
        assert b["interim"] == "B 临时" and interims[-1] == "B 临时"
        assert stub._voice_interim_owner == b["token"], "B 的 interim 归属 B"
        App._on_voice_result(stub, 1, {"status": 1, "rawText": "A 终稿"})
        assert appended == [("A 终稿", False)], "owner 为他会话：不得清 active 临时行"
        assert a["seg_no"] == 1, a
        assert b["seg_no"] == 0 and b["seen_final"] is False, b
        assert b["interim"] == "B 临时", "B 的临时行不得被 A 的 final 清掉"
        assert interims[-1] == "B 临时", interims
        App._on_voice_result(stub, 2, {"status": 1, "rawText": "B 终稿"})
        assert appended == [("A 终稿", False), ("B 终稿", True)], appended
        assert b["seg_no"] == 1, b
    print("[ok] 重叠会话按 token 归位：A final 归 A（owner=B 保留），B 不受影响")


def test_voice_append_final_clear_interim_gate():
    """No Tk: finalizing a non-active session (clear_interim=False) must not delete the interim line in the recognition area."""
    import types as _types

    from app import App

    class _Widget:
        def __init__(self):
            self.deleted = []
            self.inserted = []

        def configure(self, **_kwargs):
            pass

        def tag_ranges(self, _tag):
            return ("2.0", "2.3")

        def delete(self, start, end):
            self.deleted.append((start, end))

        def insert(self, index, text, tag=None):
            self.inserted.append((text, tag))

        def see(self, _index):
            pass

        def index(self, _spec):
            return "1.0"

    with _temp_debug_log():
        widget = _Widget()
        stub = _types.SimpleNamespace(voice_text=widget,
                                      _voice_trim_lines=App._voice_trim_lines)

        App._voice_append_final(stub, "A 旧会话终稿", clear_interim=False)
        assert widget.deleted == [], "非 active 定稿不得清 interim"
        assert widget.inserted == [("A 旧会话终稿\n", "final")], widget.inserted

        App._voice_append_final(stub, "B 终稿")  # Default True: clear interim normally
        assert widget.deleted == [("2.0", "2.3")], widget.deleted
    print("[ok] _voice_append_final clear_interim 门控（非 active 不清临时行）")


def test_released_final_clears_own_interim():
    """No-Tk regression (user scenario): with no active session, a released session's finalization clears its own interim awaiting recalibration."""
    from app import App

    with _temp_debug_log():
        stub, _records = _voice_key_stub()
        a = _start_and_release(stub)
        stub._voice_set_interim("A 待校准", owner=a["token"])
        appended = []
        stub._voice_append_final = (
            lambda text, clear_interim=True: appended.append((text, clear_interim)))
        App._on_voice_result(stub, a["token"], {"status": 1, "rawText": "A 定稿"})
        assert appended == [("A 定稿", True)], "owner 即本会话：定稿须清自身 interim"
    print("[ok] 释放后定稿清自身 interim（无 active，用户场景）")


def test_released_final_clears_stale_own_interim_with_active_other():
    """No-Tk regression: B is active but has no interim yet (owner is still A) → A's final clears A's stale line."""
    from app import App

    with _temp_debug_log():
        stub, _records = _voice_key_stub()
        a = _start_and_release(stub)
        stub._voice_set_interim("A 待校准", owner=a["token"])
        App._on_voice_key(stub, "dev-1", 2, True)  # B is active, no interim produced yet
        b = stub._voice_session
        assert b is not a and stub._voice_interim_owner == a["token"]
        appended = []
        stub._voice_append_final = (
            lambda text, clear_interim=True: appended.append((text, clear_interim)))
        App._on_voice_result(stub, a["token"], {"status": 1, "rawText": "A 定稿"})
        assert appended == [("A 定稿", True)], "owner=A 且 B 无 interim：须清 A 的旧行"
    print("[ok] B active 尚无 interim（owner 仍为 A）：A 定稿清旧行")


def test_active_final_resets_interim_owner():
    """No-Tk regression: finalizing the active session clears the interim and resets owner to None (no stale ownership left behind)."""
    from app import App

    with _temp_debug_log():
        stub, records = _voice_key_stub()
        App._on_voice_key(stub, "dev-1", 2, True)
        a = stub._voice_session
        App._on_voice_result(stub, a["token"], {"status": 0, "rawText": "A 临时"})
        assert stub._voice_interim_owner == a["token"], "active interim 须登记归属"
        App._on_voice_result(stub, a["token"], {"status": 1, "rawText": "A 定稿"})
        assert records.finals == ["A 定稿"]
        assert stub._voice_interim_owner is None, "active 定稿清除 interim 即 owner=None"
        assert records.interims[-1] == ""
    print("[ok] active 定稿后 interim owner 归 None")


def test_overlapping_released_sessions_route_by_token():
    """No-Tk regression: both A and B have been released (overlapping sessions); each late final belongs to its own session."""
    from app import App

    with _temp_debug_log():
        a = _token_session(1, translate=False)
        b = _token_session(2, translate=False)
        stub, finals, _interims = _routing_stub({1: a, 2: b})
        App._on_voice_result(stub, 2, {"status": 1, "rawText": "B 的 final"})
        App._on_voice_result(stub, 1, {"status": 1, "rawText": "A 的 final"})
        assert finals == ["B 的 final", "A 的 final"], finals
        assert a["seg_no"] == 1 and b["seg_no"] == 1, (a, b)
    print("[ok] 双释放会话各自晚到 final 按 token 归位")


def test_pending_translation_routes_after_other_session():
    """No-Tk regression: A's in-flight translation is backfilled via token routing; B's lifecycle does not affect A."""
    import queue as _queue
    import threading
    import types as _types

    from app import App

    with _temp_debug_log():
        a = _token_session(1, translate=True, seen_final=True, pending=1,
                           finished=False, released=False, deadline_delta=0.0)
        b = _token_session(2, translate=False, seen_final=False, released=False)
        ui = _queue.Queue()
        after_calls, states, translations = [], [], []
        stub = _types.SimpleNamespace(
            _cloud_ui=ui, _voice_session=a, _voice_by_token={1: a, 2: b},
            _pcm_dropped=0, _lib_log=_queue.Queue(),
            _voice_io_lock=threading.Lock(),
            after=lambda ms, fn: after_calls.append((ms, fn)),
            _voice_set_state=lambda *args, **kwargs: states.append(kwargs),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._finish_pcm_dump = lambda sess: App._finish_pcm_dump(stub, sess)
        stub._snapshot_pcm_stats = lambda sess: App._snapshot_pcm_stats(stub, sess)
        stub._release_voice_session = lambda sess: App._release_voice_session(stub, sess)
        stub._maybe_clear_voice_session = (
            lambda sess: App._maybe_clear_voice_session(stub, sess))
        stub._on_voice_deadline = lambda sess: App._on_voice_deadline(stub, sess)
        stub._clear_voice_session = lambda sess: App._clear_voice_session(stub, sess)
        stub._voice_append_translation = (
            lambda seg, text: translations.append((seg, text)))

        ui.put({"op": "finished", "session": a})
        App._drain_cloud_ui(stub)
        assert stub._voice_session is None and a["released"] is True
        assert stub._voice_by_token.get(1) is a, "pending>0 保留会话身份"
        assert states[-1] == {"引擎": "Finishing(译文回填中)", "录音": "off"}, states

        stub._voice_session = b
        ui.put({"op": "finished", "session": b})
        App._drain_cloud_ui(stub)
        assert stub._voice_session is None and b["released"] is True
        assert stub._voice_by_token.get(1) is a, "A 仍须可路由"

        ui.put({"op": "translation", "session": a, "seg": 1, "code": 0,
                "payload": {"dst": [{"translate_text": "old"}]}})
        App._drain_cloud_ui(stub)
        assert translations == [(1, "old")], translations
        assert a["pending_translations"] == 0, a
        assert 1 not in stub._voice_by_token, "finished+seen_final+pending=0 立即清理"
        assert stub._voice_by_token.get(2) is b, "B 不受影响"

        # B's timed cleanup is not affected by A.
        _delay_ms, callback = after_calls[-1]
        callback()
        assert 2 not in stub._voice_by_token and stub._voice_session is None
    print("[ok] A 在途译文经 token 回填（B 生命周期不影响；回填完立即清理）")


def test_late_empty_final_skips_translation():
    """No-Tk regression: a late empty final only sets seen_final and skip-empty; subsequent finals with the same token still belong to that session."""
    from app import App

    with _temp_debug_log():
        a = _token_session(1)
        stub, finals, _interims = _routing_stub({1: a})
        App._on_voice_result(stub, 1, {"status": 1, "rawText": ""})
        assert a["seen_final"] is True and finals == [] and a["seg_no"] == 0, a
        assert stub._cloud_cmds.empty(), "空终稿不入翻译队列"
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("decision=skip-empty" in line for line in lines), lines

        App._on_voice_result(stub, 1, {"status": 1, "rawText": "再来"})
        assert finals == ["再来"] and a["seg_no"] == 1, (finals, a)
        assert a["pending_translations"] == 1, a
    print("[ok] 晚到空 final skip-empty；同 token 后续 final 仍归该会话")


def test_mt_pending_does_not_block_new_session():
    """No-Tk regression: a key press during MT backfill can open a new session; the old translation is backfilled via token, and cleanup of the old session does not touch the new session."""
    import itertools as _itertools
    import queue as _queue
    import types as _types

    from app import App, LATE_FINAL_GRACE_SECS

    with _temp_debug_log():
        recent = _token_session(1, seen_final=True, finished=True, pending=1)
        after_calls, states = [], []

        class _Voice:
            def create(self, kind, config, cb, user=None):
                return _types.SimpleNamespace(value=7)

            def start(self, kind, handle):
                return 0

        class _Dm:
            def start_record(self, handle, addr):
                return 0

        stub = _types.SimpleNamespace(
            _voice_session=None, _voice_by_token={1: recent},
            _voice_token_seq=1,
            _voice_closed=False, _voice_available=True, _translate_available=True,
            devices={"dev-1": {"product_no": "1044", "mac": "11:22:33:44:55:66"}},
            dm=_Dm(), voice=_Voice(), handle=1, _pcm_dropped=0,
            _lib_log=_queue.Queue(),
            _on_voice_event=lambda *a: None,
            _voice_stop_record_quiet=lambda addr: None,
            _cloud_cmds=_queue.PriorityQueue(), _cloud_seq=_itertools.count(),
            after=lambda ms, fn: after_calls.append((ms, fn)),
            _voice_set_state=lambda *a, **k: states.append(k),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._queue_cloud_cmd = lambda prio, cmd: App._queue_cloud_cmd(stub, prio, cmd)
        stub._maybe_clear_voice_session = (
            lambda sess: App._maybe_clear_voice_session(stub, sess))
        stub._on_voice_deadline = lambda sess: App._on_voice_deadline(stub, sess)
        stub._clear_voice_session = lambda sess: App._clear_voice_session(stub, sess)
        stub._voice_start = lambda addr, kind: App._voice_start(stub, addr, kind)

        App._on_voice_key(stub, "dev-1", 2, True)
        assert stub._voice_session is not None, "MT 回填期按键必须能开新会话"
        assert stub._voice_session is not recent and stub._voice_session["translate"]
        assert stub._voice_session["token"] == 2, stub._voice_session
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("start idx=2" in line for line in lines), lines
        assert not any("skip: busy" in line for line in lines), lines

        # Old session translation backfill: appended via token routing; when pending reaches zero and finished+seen_final are already set → clean up immediately.
        stub._cloud_ui = _queue.Queue()
        stub._cloud_ui.put({"op": "translation", "session": recent, "seg": 1, "code": 0,
                            "payload": {"dst": [{"translate_text": "hello"}]}})
        translations = []
        stub._voice_append_translation = lambda seg, text: translations.append((seg, text))
        stub._pcm_dropped = 3
        App._drain_cloud_ui(stub)
        assert translations == [(1, "hello")], translations
        assert recent["pending_translations"] == 0, recent
        assert 1 not in stub._voice_by_token, "译文清零后旧会话清理"
        assert stub._pcm_dropped == 3, "新会话进行中不得重置丢帧计数"
        assert states[-1] == {"引擎": "Listening", "录音": "on", "会话": "dev-1 键2 iat(普通话)"}, states
        assert stub._voice_session is not None, "新会话不受旧会话清理影响"
        assert LATE_FINAL_GRACE_SECS == 1.0
    print("[ok] MT 回填期不阻塞新会话（旧译文回填 + 旧会话清理不碰新会话）")


def _voice_key_stub():
    """No-Tk stub: real method bindings and records for the key press → recording → IAT → release-finalization chain."""
    import functools as _functools
    import itertools as _itertools
    import queue as _queue
    import threading as _threading
    import types as _types

    from app import App

    class _Voice:
        def __init__(self):
            self.users = []

        def create(self, kind, config, cb, user=None):
            self.users.append(user)
            return _types.SimpleNamespace(value=7)

        def start(self, kind, handle):
            return 0

        def end(self, kind, handle):
            return 0

    class _Dm:
        def start_record(self, handle, addr):
            return 0

        def stop_record(self, handle, addr):
            return 0

    records = _types.SimpleNamespace(
        after=[], states=[], finals=[], interims=[], translations=[])
    stub = _types.SimpleNamespace(
        _voice_session=None, _voice_by_token={}, _voice_token_seq=0,
        _voice_interim_owner=None,
        _voice_closed=False, _voice_available=True, _translate_available=True,
        devices={"dev-1": {"product_no": "1044", "mac": "11:22:33:44:55:66"}},
        dm=_Dm(), voice=_Voice(), handle=1, _pcm_dropped=0,
        _cloud_cmds=_queue.PriorityQueue(), _cloud_seq=_itertools.count(),
        _cloud_ui=_queue.Queue(), _lib_log=_queue.Queue(),
        _voice_io_lock=_threading.Lock(),
        after=lambda ms, fn: records.after.append((ms, fn)),
        _voice_set_state=lambda *args, **kwargs: records.states.append(kwargs),
        _voice_append_final=lambda text, clear_interim=True: records.finals.append(text),
        _voice_append_translation=lambda seg, text: records.translations.append((seg, text)),
        _voice_stop_record_quiet=lambda addr: None,
        _on_voice_event=lambda *args: None,
    )

    def _set_interim(text, owner=None):
        stub._voice_interim_owner = owner if text else None
        records.interims.append(text)

    stub._voice_set_interim = _set_interim
    for name in ("_queue_lib_log", "_queue_cloud_cmd", "_maybe_clear_voice_session",
                 "_on_voice_deadline", "_clear_voice_session", "_voice_finish_engine",
                 "_voice_stop_flow", "_voice_abort_flow", "_release_voice_session",
                 "_snapshot_pcm_stats", "_finish_pcm_dump", "_handle_final",
                 "_on_voice_result"):
        setattr(stub, name, _functools.partial(getattr(App, name), stub))
    stub._voice_start = lambda addr, kind: App._voice_start(stub, addr, kind)
    return stub, records


def _start_and_release(stub, kind=2):
    """Press and release the key, returning the released (recent) session (no finished op produced)."""
    from app import App

    App._on_voice_key(stub, "dev-1", kind, True)
    session = stub._voice_session
    App._on_voice_key(stub, "dev-1", kind, False)
    return session


def test_release_frees_busy_immediately():
    """No-Tk regression: release frees busy immediately (without waiting for a finished op); a key press during the finalization window can open a new session."""
    from app import App

    with _temp_debug_log():
        stub, records = _voice_key_stub()
        App._on_voice_key(stub, "dev-1", 2, True)
        a = stub._voice_session
        assert a is not None and a["translate"] is True
        assert stub.voice.users == [a["token"]], "token 须经 user 透传给 create"

        App._on_voice_key(stub, "dev-1", 2, False)  # Release: release immediately after end succeeds
        assert stub._voice_session is None, "抬起必须立即释放 busy（无 finished op）"
        assert stub._voice_by_token.get(a["token"]) is a and a["released"] is True, a
        assert a["recent_deadline"] > time.monotonic(), a
        assert a["finished"] is False, "finished op 尚未到达"

        # User presses again almost simultaneously: must not skip due to busy (real-device 11.293 scenario).
        App._on_voice_key(stub, "dev-1", 2, True)
        assert stub._voice_session is not None and stub._voice_session is not a
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert not any("skip: busy" in line for line in lines), lines
        assert records.states[-1] == {"引擎": "Listening", "录音": "on", "会话": "dev-1 键2 iat(普通话)"}
    print("[ok] 抬起即释放 busy（finished op 前按键不再被跳过）")


def test_late_final_after_release_routes_to_owner():
    """No-Tk regression: after key release (no finished op), a late final is placed by token; even if B has an interim, it is not mistranslated."""
    from app import App

    with _temp_debug_log():
        stub, records = _voice_key_stub()
        a = _start_and_release(stub)
        assert a["seen_final"] is False and stub._voice_by_token.get(a["token"]) is a

        App._on_voice_result(stub, a["token"], {"status": 1, "rawText": "晚到文本"})
        assert records.finals == ["晚到文本"], records.finals
        assert a["seen_final"] is True and a["seg_no"] == 1, a
        _prio, _seq, finish_cmd = stub._cloud_cmds.get_nowait()
        assert _prio == 0 and finish_cmd["op"] == "finish"
        _prio, _seq, cmd = stub._cloud_cmds.get_nowait()
        assert _prio == 1 and cmd["op"] == "translate" and cmd["session"] is a, cmd

    with _temp_debug_log():
        stub, records = _voice_key_stub()
        a = _start_and_release(stub)
        App._on_voice_key(stub, "dev-1", 2, True)  # B is active and already has an interim
        b = stub._voice_session
        assert b is not a
        App._on_voice_result(stub, b["token"], {"status": 0, "rawText": "B 临时"})
        assert b["interim"] == "B 临时"
        App._on_voice_result(stub, a["token"], {"status": 1, "rawText": "A 晚到"})
        assert records.finals == ["A 晚到"], records.finals
        assert a["seen_final"] is True and a["seg_no"] == 1, a
        assert b["seg_no"] == 0 and b["interim"] == "B 临时", b
        assert records.interims[-1] == "B 临时", "A 的 final 不得清掉 B 的临时行"
    print("[ok] 松手后晚到 final 按 token 归位（无 active / B 已有 interim）")


def test_finished_op_releases_and_clears():
    """No-Tk regression: a finished op lands on an already-released session: stats are recorded and the timed cleanup does not touch the new session."""
    from app import App

    with _temp_debug_log():
        stub, records = _voice_key_stub()
        a = _start_and_release(stub)
        stub._cloud_ui.put({"op": "finished", "session": a})
        App._drain_cloud_ui(stub)
        assert a["finished"] is True, a
        assert stub._voice_session is None
        assert stub._voice_by_token.get(a["token"]) is a
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("finished pending=0 seg_no=0" in line for line in lines), lines
        assert any("energy rms=" in line for line in lines), lines
        assert records.states[-1] == {"引擎": "Finishing", "录音": "off"}, records.states
        assert records.after, "宽限清理须已调度"

        # New session in progress: A's grace-period timed cleanup must not touch the new session's status line or dropped-frame count.
        App._on_voice_key(stub, "dev-1", 2, True)
        b = stub._voice_session
        stub._pcm_dropped = 3
        _delay_ms, callback = records.after[-1]
        callback()
        assert a["token"] not in stub._voice_by_token, "到点必须清理会话身份"
        assert stub._voice_session is b and stub._pcm_dropped == 3
        assert records.states[-1] == {"引擎": "Listening", "录音": "on", "会话": "dev-1 键2 iat(普通话)"}
    print("[ok] finished op 落在已松手会话（记录统计 + 到点清理不碰新会话）")


def test_wait_voice_finished_after_release():
    """No-Tk regression: waiting for finished on window close: already released / no match / end exception with the session still active all finalize by identity."""
    from app import App

    with _temp_debug_log():
        stub, _records = _voice_key_stub()
        a = _start_and_release(stub)
        assert App._wait_voice_finished(stub, 0.05) is False, "无 finished op：有界超时"
        stub._cloud_ui.put({"op": "finished", "session": a})
        assert App._wait_voice_finished(stub, 0.5) is True
        assert a["finished"] is True and stub._voice_session is None
        assert stub._cloud_ui.empty(), "wait 必须消费匹配的 finished op"
        assert stub._voice_by_token.get(a["token"]) is a, "宽限内身份保留"

    with _temp_debug_log():
        # Identity already cleaned up (no unfinished session): wait returns true immediately, but must not swallow another session's finished op.
        stub, _records = _voice_key_stub()
        other = {"token": 9, "finished": True}
        stub._cloud_ui.put({"op": "finished", "session": other})
        assert App._wait_voice_finished(stub, 0.05) is True
        assert not stub._cloud_ui.empty(), "无匹配会话时不得消费他人 finished op"

    with _temp_debug_log():
        stub, _records = _voice_key_stub()

        def _boom(kind, handle):
            raise RuntimeError("end failed")

        stub.voice.end = _boom
        App._on_voice_key(stub, "dev-1", 2, True)
        a = stub._voice_session
        App._on_voice_key(stub, "dev-1", 2, False)  # end exception: do not release (stay busy)
        assert stub._voice_session is a, "end 异常维持 busy（等 finished 兜底）"
        stub._cloud_ui.put({"op": "finished", "session": a})
        assert App._wait_voice_finished(stub, 0.5) is True
        assert stub._voice_session is None and a["released"] is True
        assert a["finished"] is True and stub._cloud_ui.empty()
    print("[ok] 关窗等待 finished（token 身份 / 无匹配不吞他人 op / end 异常兜底释放）")


def test_manager_lifecycle():
    dm = DeviceManagerLib()
    events = []

    def on_event(code, data, size, addr, _command_id, _user):
        events.append(code)

    # Enable USB only, to avoid Bluetooth permission prompts on hardware-less CI.
    config = DmConfig(device_names=None, paired_only=1, enable_usb=1, enable_ble=0,
                      usb_scan_interval_ms=0, flags=1)
    handle = dm.create(config, on_event)
    try:
        assert dm.start(handle) == 0, dm.last_error()
        time.sleep(0.5)
        assert dm.device_count(handle) >= 0
        assert dm.list_devices(handle) is not None
        assert dm.stop(handle) == 0
    finally:
        assert dm.destroy(handle) == 0
    print("[ok] 管理器 create/start/stop/destroy（无硬件）")


def test_tk_widgets():
    """Tk widget self-test: list grouping, detail panel, and combo box stay in sync with actual device values (no hardware).

    Skipped when the current interpreter lacks Tcl (not used as an acceptance criterion).
    """
    import tkinter as tk

    from app import App, MEETING_STATE_IDLE, MEETING_STATE_RUNNING
    from constants import OCR_EVENT_PAGE, OCR_STATE_IDLE, OCR_STATE_RUNNING

    try:
        app = App()
    except tk.TclError as exc:
        print(f"[skip] 当前解释器 Tk 不可用，跳过控件自检：{exc}")
        return

    try:
        app.handle = None
        app.devices = {
            "3#0a0b0c0d0e0f": {
                "device_type": "mouse", "conn_type": 2, "product_no": "1044",
                "mac": "ff:ee:dd:cc:bb:aa", "version": "1.0.1.7", "battery": 90,
                "dpi": 1600, "polling_rate": 1000, "unsynced_file_count": 7,
                "theme": {"light_effect": 3, "rgb": [170, 0, 0], "brightness": 170},
                "receiver": {"receiver_addr": "3", "dongle_product_no": "5000"},
            },
            "3": {
                "device_type": "dongle", "conn_type": 2,
                "receiver": {"dongle_product_no": "5000", "dongle_version": "1.0.0.1",
                             "dongle_mac": "11:22:33:44:55:66",
                             "receiver_addr": "3"},
            },
        }
        app._render_tree()
        assert app.tree.exists("3#0a0b0c0d0e0f")
        app.selected_key = "3#0a0b0c0d0e0f"
        app._build_detail(app.selected_key)
        app._sync_detail_values()
        # issue 3: combo box matches actual device values.
        assert app.dpi_var.get() == "1600", app.dpi_var.get()
        assert app.rate_var.get() == "1000", app.rate_var.get()
        assert app.effect_var.get() == "呼吸", app.effect_var.get()
        assert app.brightness_var.get() == "中", app.brightness_var.get()
        # issue 4: breathing mode offers two selectable colors, and the primary color drops brightness encoding.
        assert str(app.color2_btn["state"]) == "normal"
        assert app.color1 == [255, 0, 0], app.color1
        # issue 2: light brightness display.
        assert app.info_vars["light_brightness"].get() == "中"
        assert app.info_vars["unsynced_file_count"].get() == "7"

        # bug1 regression: for a DPI the user has selected but not yet applied, polling readback must not snap back to the device's old value.
        app.dpi_var.set("3200")
        app._mark_pending("dpi")
        app._sync_detail_values()
        assert app.dpi_var.get() == "3200", app.dpi_var.get()
        # After a successful apply, the optimistic value holds; it is cleared once the device readback matches.
        app._commit_attr(app.selected_key, "dpi", 3200)
        app._sync_detail_values()
        assert app.dpi_var.get() == "3200", app.dpi_var.get()
        app.devices[app.selected_key]["dpi"] = 3200
        app._clear_confirmed_optimistic()
        assert "dpi" not in app._optimistic_attrs.get(app.selected_key, {})
        # An explicit refresh discards the pending value and returns to the device's true value.
        app.dpi_var.set("800")
        app._mark_pending("dpi")
        app._clear_edits(app.selected_key)
        app._sync_detail_values()
        assert app.dpi_var.get() == "3200", app.dpi_var.get()

        # bug2/3 regression: incremental updates of the receiver sublist preserve the user's selection.
        app.selected_key = "3"
        app._build_detail("3")
        app._sync_detail_values()
        assert app.paired_tree is not None
        app.paired_tree.selection_set("3#0a0b0c0d0e0f")
        app._sync_detail_values()
        assert app.paired_tree.selection() == ("3#0a0b0c0d0e0f",), app.paired_tree.selection()
        app.scanned["3#112233445566"] = {
            "receiver_key": "3", "mac": "112233445566", "device_name": "NewMouse"}
        app._refresh_scan("3")
        app.scan_tree.selection_set("3#112233445566")
        app._sync_detail_values()
        assert app.scan_tree.selection() == ("3#112233445566",), app.scan_tree.selection()
        # Arrival of new scan results does not affect the existing selection.
        app.scanned["3#665544332211"] = {
            "receiver_key": "3", "mac": "665544332211", "device_name": "Another"}
        app._sync_detail_values()
        assert app.scan_tree.selection() == ("3#112233445566",), app.scan_tree.selection()

        # Union of paired devices (session ∪ event pairing table): offline devices are also listed and their mac can be located.
        import json as _json

        app._on_dongle_connected("3", _json.dumps(
            {"mac": "112233445566", "device_name": "OfflineMouse", "state": 0}).encode())
        app._refresh_paired("3")
        assert app.paired_tree.exists("3#112233445566"), app.paired_tree.get_children()
        assert "已配对" in app.paired_tree.item("3#112233445566", "text")
        assert app.paired_view["3#112233445566"]["key"] is None
        assert app.paired_view["3#0a0b0c0d0e0f"]["key"] == "3#0a0b0c0d0e0f"
        # Cool-down after an explicit removal is recorded: subsequent duplicate reports from the receiver no longer revive the entry.
        app.paired["3"].pop("112233445566", None)
        app._mark_remove_pending("3", "112233445566")
        app._on_dongle_connected("3", _json.dumps(
            {"mac": "112233445566", "device_name": "OfflineMouse", "state": 1}).encode())
        assert "112233445566" not in app.paired["3"], "冷静期内的重复上报不应写入配对表"
        # Event panel: button/charging events actively pushed by the device are recorded row by row.
        app._append_event(0x06, "3#0a0b0c0d0e0f", (2).to_bytes(8, "little"))
        app._append_event(0x11, "3#0a0b0c0d0e0f", (5200).to_bytes(8, "little"))
        rows = [app.event_tree.item(iid, "values")
                for iid in app.event_tree.get_children()]
        assert len(rows) == 2, rows
        assert rows[0][1] == "按键按下" and rows[0][3] == "按键索引 2"
        assert "充电中" in rows[1][3]

        # Synthesis page widgets: voice rendering/filtering/selection lookup + button state machine + log pane routing.
        app._tts_speakers = [
            {"index": 0, "display_name": "小果", "gender": "female",
             "display_language": "中文", "vcn": "x3_xiaoguo",
             "audition_text": "你好，我是小果。",
             "avatar_url": "https://cdn-img.madaogo.com/TTS/Avatar/0.png"},
            {"index": 2, "display_name": "万叔", "gender": "male",
             "display_language": "中文", "vcn": "x2_wanshu", "avatar_url": ""},
        ]
        app._refresh_tts_filter_options()
        app._render_tts_speakers()
        assert app.tts_speaker_tree.exists("0") and app.tts_speaker_tree.exists("2")
        assert app.tts_count_var.get() == "2 人"
        app.tts_speaker_tree.selection_set("0")
        app._on_tts_speaker_select()
        assert app._tts_selected_speaker()["vcn"] == "x3_xiaoguo"
        # Field issue 1: selecting immediately backfills audition_text.
        assert app.tts_text.get("1.0", "end").strip() == "你好，我是小果。", \
            app.tts_text.get("1.0", "end")
        assert "已填入试听文本" in app.tts_selected_var.get(), app.tts_selected_var.get()
        # Field issue 2: parameter widgets default to 50 (constants value).
        assert app._tts_param_values() == {"speed": 50, "volume": 50, "pitch": 50}, \
            app._tts_param_values()
        # Field issues 3/4: control buttons use a two-row grid (row 1: audition/play/synthesize to disk, row 2: pause/resume/stop).
        control_names = ("audition", "play", "synth", "pause", "resume", "stop")
        rows = {name: int(app._tts_buttons[name].grid_info()["row"])
                for name in control_names}
        assert rows == {"audition": 0, "play": 0, "synth": 0,
                        "pause": 1, "resume": 1, "stop": 1}, rows
        cols = {name: int(app._tts_buttons[name].grid_info()["column"])
                for name in control_names}
        assert cols == {"audition": 0, "play": 1, "synth": 2,
                        "pause": 0, "resume": 1, "stop": 2}, cols
        assert "女声" in app.tts_speaker_tree.item("0", "values")[2]
        app.tts_name_filter.set("万")
        app._render_tts_speakers()
        assert app.tts_speaker_tree.exists("2") and not app.tts_speaker_tree.exists("0")
        assert app.tts_count_var.get() == "1 人"
        app.tts_name_filter.set("")
        app.tts_gender_filter.set("女声")
        app._render_tts_speakers()
        assert app.tts_speaker_tree.exists("0") and not app.tts_speaker_tree.exists("2")
        app._tts_state = "playing"
        app._apply_tts_controls()
        assert str(app._tts_buttons["pause"]["state"]) == "normal"
        assert str(app._tts_buttons["play"]["state"]) == "disabled"
        assert str(app._tts_buttons["stop"]["state"]) == "normal"
        # Status line with a status hint (explains why buttons are disabled).
        app._tts_set_state("playing")
        assert "可暂停/停止" in app.tts_state_var.get(), app.tts_state_var.get()
        app._tts_state = "idle"
        app._apply_tts_controls()
        assert str(app._tts_buttons["synth"]["state"]) == "normal"
        assert str(app._tts_buttons["stop"]["state"]) == "disabled"

        # Meeting page controls: language/role_type dropdowns + button state machine + segmented row rendering (spk tag).
        assert app.meeting_lang_combo.get() == "中文"
        assert app.meeting_role_combo.get() == "通用"
        assert str(app._meeting_buttons["start"]["state"]) == "normal"
        assert str(app._meeting_buttons["stop"]["state"]) == "disabled"
        assert str(app._meeting_buttons["export"]["state"]) == "normal"
        app._meeting_set_state(MEETING_STATE_RUNNING)
        assert str(app._meeting_buttons["start"]["state"]) == "disabled"
        assert str(app._meeting_buttons["stop"]["state"]) == "normal"
        assert str(app._meeting_buttons["export"]["state"]) == "disabled"
        app._meeting_set_state(MEETING_STATE_IDLE)
        assert str(app._meeting_buttons["start"]["state"]) == "normal"
        app._meeting_append_row(("01:01", "说话人2", "你好"))
        children = app.meeting_tree.get_children()
        assert len(children) == 1, children
        assert tuple(app.meeting_tree.item(children[0], "values")) == (
            "01:01", "说话人2", "你好")
        assert tuple(app.meeting_tree.item(children[0], "tags")) == ("spk2",)

        # OCR page controls: mode/target language + button state machine + result area rendering (no network).
        assert app.ocr_mode_combo.get() == "通用"
        assert app.ocr_target_combo.get() == "中文"
        assert str(app.ocr_target_combo["state"]) == "disabled", "通用模式目标语言置灰"
        assert str(app._ocr_buttons["start"]["state"]) == "disabled", "未选图不可开始"
        assert str(app._ocr_buttons["cancel"]["state"]) == "disabled"
        assert str(app._ocr_buttons["export"]["state"]) == "disabled"
        app.ocr_mode_combo.set("翻译")
        app._ocr_on_mode_change()
        assert str(app.ocr_target_combo["state"]) == "readonly"
        app.ocr_target_combo.set("英语")
        assert app._ocr_target_value() == "en"

        # Debug log: UI rendering and file dumping contain the same line (tempfile isolation, does not pollute the repo).
        with _temp_debug_log() as log_file:
            app._queue_lib_log("api", "smoke-log-a")
            app._queue_lib_log("key", "smoke-log-b")
            app._queue_lib_log("tts", "smoke-log-tts")
            app._queue_lib_log("rtasr", "smoke-log-rtasr")
            app._queue_lib_log("ocr", "smoke-log-ocr")
            app._drain_lib_log()
            voice_content = app.voice_log_text.get("1.0", "end")
            tts_content = app.tts_log_text.get("1.0", "end")
            meeting_content = app.meeting_log_text.get("1.0", "end")
            ocr_content = app.ocr_log_text.get("1.0", "end")
            assert "smoke-log-a" in voice_content and "smoke-log-b" in voice_content
            assert "smoke-log-tts" not in voice_content, "tts 日志不得混入语音页"
            assert "smoke-log-rtasr" not in voice_content, "rtasr 日志不得混入语音页"
            assert "smoke-log-ocr" not in voice_content, "ocr 日志不得混入语音页"
            assert "smoke-log-tts" in tts_content
            assert "smoke-log-rtasr" not in tts_content, "rtasr 日志不得混入合成页"
            assert "smoke-log-ocr" not in tts_content, "ocr 日志不得混入合成页"
            assert "smoke-log-rtasr" in meeting_content
            assert "smoke-log-ocr" in ocr_content
            disk = log_file.read_text("utf-8")
            assert "smoke-log-a" in disk and "smoke-log-b" in disk, disk
            assert "smoke-log-tts" in disk, disk
            assert "smoke-log-rtasr" in disk, disk
            assert "smoke-log-ocr" in disk, disk

            # OCR image selection → file info/buttons; generic result and document page row rendering (minimal reproduction).
            png = log_file.parent / "ocr_smoke.png"
            png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 8)
            app._ocr_set_image(str(png))
            assert app._ocr_image_path == str(png)
            assert "魔数格式: png" in app.ocr_file_info_var.get()
            assert str(app._ocr_buttons["start"]["state"]) == "normal"
            app.ocr_mode_combo.set("通用")
            app._ocr_on_mode_change()
            app._ocr_result({"op": "result", "mode": "general", "code": 0,
                             "payload": {"paragraphs": [{"text": "一行结果"}]}})
            assert "一行结果" in app.ocr_general_text.get("1.0", "end")
            assert "通用识别完成：1 段" in app.ocr_state_var.get()
            app.ocr_mode_combo.set("文档")
            app._ocr_on_mode_change()
            app._ocr_state = OCR_STATE_RUNNING
            app._apply_ocr_controls()
            assert str(app._ocr_buttons["cancel"]["state"]) == "normal"
            app._ocr_events.put((OCR_EVENT_PAGE,
                                 '{"action":"page","data":{"page":1,"total":2,'
                                 '"items":[{"text":"页内文本"}]}}'.encode("utf-8")))
            app._drain_ocr_events()
            assert app.ocr_document_progress_var.get() == "第 1/2 页"
            assert tuple(app.ocr_document_tree.item(
                app.ocr_document_tree.get_children()[0], "values")) == (
                    "1", "页内文本")
            app._ocr_state = OCR_STATE_IDLE
            app._apply_ocr_controls()
    finally:
        app.destroy()
    print("[ok] Tk 控件自检（列表/详情/下拉同步/待发保护/子表选中保留 + 日志落盘）")


def test_tts_button_states():
    """Playback control button state machine: idle/loading/synthesizing/playing/paused/stopping."""
    from app import tts_button_states
    from constants import (
        TTS_STATE_IDLE,
        TTS_STATE_LOADING,
        TTS_STATE_PAUSED,
        TTS_STATE_PLAYING,
        TTS_STATE_STOPPING,
        TTS_STATE_SYNTHESIZING,
    )

    idle = tts_button_states(TTS_STATE_IDLE)
    assert idle == {"audition": "normal", "synth": "normal", "play": "normal",
                    "pause": "disabled", "resume": "disabled", "stop": "disabled"}, idle
    for state in (TTS_STATE_LOADING, TTS_STATE_STOPPING):
        states = tts_button_states(state)
        assert all(value == "disabled" for value in states.values()), (state, states)
    synth = tts_button_states(TTS_STATE_SYNTHESIZING)
    assert synth["stop"] == "normal"
    assert synth["play"] == synth["pause"] == synth["resume"] == "disabled"
    assert synth["audition"] == synth["synth"] == "disabled"
    playing = tts_button_states(TTS_STATE_PLAYING)
    assert playing["stop"] == "normal" and playing["pause"] == "normal"
    assert playing["resume"] == "disabled" and playing["play"] == "disabled"
    paused = tts_button_states(TTS_STATE_PAUSED)
    assert paused["stop"] == "normal" and paused["resume"] == "normal"
    assert paused["pause"] == "disabled" and paused["play"] == "disabled"
    print("[ok] TTS 按钮状态机（idle/loading/synth/playing/paused/stopping）")


def test_tts_speaker_filter():
    """Speaker filtering: name substring (case-insensitive) + exact gender/language match."""
    from app import tts_filter_speakers, tts_gender_filter_value

    speakers = [
        {"index": 0, "display_name": "小果", "gender": "female", "display_language": "中文"},
        {"index": 2, "display_name": "万叔", "gender": "male", "display_language": "中文"},
        {"index": 9, "display_name": "Ling", "gender": "female", "display_language": "English"},
        "junk",
    ]
    assert [s["index"] for s in tts_filter_speakers(speakers)] == [0, 2, 9]
    assert [s["index"] for s in tts_filter_speakers(speakers, name="万")] == [2]
    assert [s["index"] for s in tts_filter_speakers(speakers, name="ling")] == [9]
    assert [s["index"] for s in tts_filter_speakers(speakers, gender="female")] == [0, 9]
    assert [s["index"] for s in tts_filter_speakers(speakers, language="中文")] == [0, 2]
    assert [s["index"] for s in tts_filter_speakers(
        speakers, name="ling", gender="female", language="English")] == [9]
    assert tts_filter_speakers(None, "x") == []
    assert tts_gender_filter_value("女声") == "female"
    assert tts_gender_filter_value("全部") == ""
    assert tts_gender_filter_value("") == ""
    assert tts_gender_filter_value("unknown") == "unknown"
    print("[ok] 发音人筛选（名称/性别/语言 + 展示标签回射）")


def test_tts_speaker_select_fills_audition_text():
    """No Tk: selecting a speaker fills in audition_text (the same selection does not overwrite edits); without audition text, leave unchanged."""
    import types as _types

    from app import App

    class _Var:
        def __init__(self):
            self.value = None

        def set(self, value):
            self.value = value

    class _Text:
        def __init__(self, content=""):
            self.content = content
            self.deleted = []

        def get(self, *_args):
            return self.content

        def delete(self, start, end):
            self.deleted.append((start, end))
            self.content = ""

        def insert(self, _index, text):
            self.content = text

    class _Tree:
        def __init__(self, selection=()):
            self._selection = tuple(selection)

        def selection(self):
            return self._selection

    def _stub(speaker, iid="3"):
        stub = _types.SimpleNamespace(
            _tts_speaker_view={iid: speaker} if speaker is not None else {},
            tts_speaker_tree=_Tree((iid,) if speaker is not None else ()),
            tts_selected_var=_Var(), tts_text=_Text("旧内容"),
            _tts_last_speaker_iid=None,
        )
        stub._tts_selected_speaker = lambda: App._tts_selected_speaker(stub)
        return stub

    speaker = {"index": 3, "vcn": "x4_lingyuyan", "display_name": "聆玉言",
               "audition_text": "  你好，我是聆玉言。  "}
    stub = _stub(speaker)
    App._on_tts_speaker_select(stub)
    assert stub.tts_text.content == "你好，我是聆玉言。", stub.tts_text.content
    assert stub.tts_text.deleted == [("1.0", "end")], stub.tts_text.deleted
    assert "已填入试听文本" in stub.tts_selected_var.value, stub.tts_selected_var.value
    assert "聆玉言" in stub.tts_selected_var.value, stub.tts_selected_var.value
    assert "x4_lingyuyan" in stub.tts_selected_var.value, stub.tts_selected_var.value

    # The same selection (reused by filter re-render) must not overwrite user edits.
    stub.tts_text.content = "用户编辑"
    App._on_tts_speaker_select(stub)
    assert stub.tts_text.content == "用户编辑", "重复触发不得覆盖用户编辑"

    # Switching speakers: refill.
    stub._tts_speaker_view = {"5": {"index": 5, "vcn": "x2_wanshu",
                                    "display_name": "万叔",
                                    "audition_text": "你好，我是万叔。"}}
    stub.tts_speaker_tree = _Tree(("5",))
    App._on_tts_speaker_select(stub)
    assert stub.tts_text.content == "你好，我是万叔。", stub.tts_text.content

    # No audition_text: keep the text unchanged and show a hint.
    stub = _stub({"index": 7, "vcn": "x1_xiaokun", "display_name": "小坤"}, iid="7")
    stub.tts_text.content = "保持不动"
    App._on_tts_speaker_select(stub)
    assert stub.tts_text.content == "保持不动", "无试听文本不得清空/改写文本框"
    assert stub.tts_text.deleted == [], "无试听文本不得删除文本框内容"
    assert "无试听文本" in stub.tts_selected_var.value, stub.tts_selected_var.value

    # Clearing selection: hint that nothing is selected and reset the fill record.
    stub = _stub(None)
    App._on_tts_speaker_select(stub)
    assert stub.tts_selected_var.value == "未选择发音人"
    print("[ok] 发音人选择回填 audition_text（重复触发不覆盖编辑；无文本保持不动）")


def test_tts_audition_validation():
    """Audition parameter validation: no selection / empty text / no index / library not loaded → no command sent; with a selection, send a play request (stub)."""
    import types as _types

    from app import App
    from constants import TTS_STATE_IDLE

    class _Tree:
        def __init__(self, selection=()):
            self._selection = tuple(selection)

        def selection(self):
            return self._selection

    class _Text:
        def __init__(self, content=""):
            self.content = content

        def get(self, *_args):
            return self.content

    def _stub(view, selection, text=""):
        submits, states = [], []
        stub = _types.SimpleNamespace(
            _tts_available=True, _tts_state=TTS_STATE_IDLE,
            _tts_speaker_view=view, tts_speaker_tree=_Tree(selection),
            tts_text=_Text(text), tts_param_vars={},
            _tts_session=None,
            _tts_submit=lambda op, **payload: submits.append((op, payload)),
            _tts_set_state=lambda state=None, text=None: states.append((state, text)),
        )
        # Bind the real gating/validation methods to cooperate with stub state (SimpleNamespace does not inherit App).
        stub._tts_available_warning = lambda: App._tts_available_warning(stub)
        stub._tts_guard_idle = lambda: App._tts_guard_idle(stub)
        stub._tts_selected_speaker = lambda: App._tts_selected_speaker(stub)
        stub._tts_require_speaker = lambda: App._tts_require_speaker(stub)
        stub._tts_text_value = lambda: App._tts_text_value(stub)
        stub._tts_param_values = lambda: App._tts_param_values(stub)
        return stub, submits, states

    stub, submits, states = _stub({}, (), text="试听文本")
    App._tts_audition(stub)
    assert submits == [] and stub._tts_session is None
    assert "请先刷新发音人列表" in str(states[-1]), states

    stub, submits, states = _stub({}, (), text="")
    App._tts_audition(stub)
    assert submits == [] and "合成文本为空" in str(states[-1]), states

    speaker = {"index": 3, "vcn": "x4_lingyuyan", "display_name": "聆玉言"}
    stub, submits, states = _stub({"3": speaker}, ("3",), text="试听文本")
    App._tts_audition(stub)
    assert len(submits) == 1 and submits[0][0] == "audition", submits
    request = submits[0][1]["request"]
    assert request["text"] == "试听文本" and request["speaker_index"] == 3, request
    assert request["speed"] == request["volume"] == request["pitch"] == 50, request
    assert stub._tts_session is not None and stub._tts_session["mode"] == "audition"
    assert states[-1][0] == "playing", states

    stub, submits, states = _stub({"3": {"index": None}}, ("3",), text="试听文本")
    App._tts_audition(stub)
    assert submits == [] and "有效 index" in str(states[-1]), states

    stub, submits, states = _stub({}, (), text="试听文本")
    stub._tts_available = False
    App._tts_audition(stub)
    assert submits == [] and "未加载" in str(states[-1]), states

    # Binding-layer audition parameter (kept for ABI, used by self-test scripts): text None/str encoded, non-str raises TypeError.
    import sdk_loader

    calls = []

    class _Audition:
        def __call__(self, handle, index, text):
            calls.append((handle, index, text))
            return 0

    tts = object.__new__(sdk_loader.TtsLib)
    tts._lib = _types.SimpleNamespace(mspeech_tts_audition=_Audition())
    assert tts.audition(None, 3) == 0
    assert tts.audition(None, 4, "你好") == 0
    assert calls == [(None, 3, None), (None, 4, "你好".encode("utf-8"))], calls
    try:
        tts.audition(None, 5, 123)
    except TypeError:
        pass
    else:
        raise AssertionError("非 str text 必须抛 TypeError")
    print("[ok] 试听参数校验（选择/空文本/缺失 index/库未加载 + play 请求字段 + ABI 编码）")


def test_tts_param_request_fields():
    """No Tk: synth/play/audition requests carry speed/volume/pitch (default 50; changed values take effect)."""
    import types as _types

    from app import App
    from constants import TTS_STATE_IDLE

    class _Var:
        def __init__(self, value):
            self.value = value

        def get(self):
            return self.value

    class _Tree:
        def __init__(self, selection=()):
            self._selection = tuple(selection)

        def selection(self):
            return self._selection

    class _Text:
        def get(self, *_args):
            return "合成文本"

    def _stub(params):
        submits = []
        stub = _types.SimpleNamespace(
            _tts_available=True, _tts_state=TTS_STATE_IDLE,
            _tts_speaker_view={"3": {"index": 3, "vcn": "x4_lingyuyan",
                                     "display_name": "聆玉言"}},
            tts_speaker_tree=_Tree(("3",)), tts_text=_Text(),
            tts_param_vars={key: _Var(value) for key, value in params.items()},
            _tts_session=None,
            _tts_submit=lambda op, **payload: submits.append((op, payload)),
            _tts_set_state=lambda state=None, text=None: None,
        )
        stub._tts_available_warning = lambda: App._tts_available_warning(stub)
        stub._tts_guard_idle = lambda: App._tts_guard_idle(stub)
        stub._tts_selected_speaker = lambda: App._tts_selected_speaker(stub)
        stub._tts_require_speaker = lambda: App._tts_require_speaker(stub)
        stub._tts_text_value = lambda: App._tts_text_value(stub)
        stub._tts_param_values = lambda: App._tts_param_values(stub)
        return stub, submits

    # Controls not built (empty dict): fall back to constants default 50.
    stub, submits = _stub({})
    App._tts_synth(stub)
    App._tts_play(stub)
    App._tts_audition(stub)
    assert [op for op, _payload in submits] == ["start", "play", "audition"], submits
    for _op, payload in submits:
        assert payload["request"]["speed"] == 50, payload
        assert payload["request"]["volume"] == 50, payload
        assert payload["request"]["pitch"] == 50, payload
        assert payload["request"]["text"] == "合成文本", payload

    stub, submits = _stub({"speed": 80, "volume": 20, "pitch": 65})
    App._tts_synth(stub)
    App._tts_play(stub)
    App._tts_audition(stub)
    assert [op for op, _payload in submits] == ["start", "play", "audition"], submits
    for _op, payload in submits:
        assert payload["request"]["speed"] == 80, payload
        assert payload["request"]["volume"] == 20, payload
        assert payload["request"]["pitch"] == 65, payload
    print("[ok] TTS 合成参数（默认 50 / 改值生效；synth/play/audition 均携带）")


def test_tts_worker_pipeline():
    """worker: lazy handle creation + serial execution; audition goes through play; callback wiring; errors go into the UI queue (stub)."""
    import queue as _queue
    import threading
    import types as _types

    from app import App

    class _Tts:
        def __init__(self):
            self.calls = []
            self.event_cb = None
            self.audio_cb = None

        def create(self, config, event_cb, audio_cb=None, user=None):
            self.calls.append(("create", config))
            self.event_cb, self.audio_cb = event_cb, audio_cb
            return _types.SimpleNamespace(value=7)

        def get_speakers_json(self):
            self.calls.append(("speakers",))
            return 0, {"is_local_fallback": False, "total_count": 1,
                       "speakers": [{"index": 0, "display_name": "小果"}]}

        def audition(self, handle, index, text=None):
            self.calls.append(("audition", index, text))
            return 0

        def start(self, handle, request):
            self.calls.append(("start", request))
            return 0

        def play(self, handle, request):
            self.calls.append(("play", request))
            return 0

        def pause_playback(self):
            self.calls.append(("pause",))
            return 0

        def resume_playback(self):
            self.calls.append(("resume",))
            return 0

        def stop(self, handle):
            self.calls.append(("stop",))
            return -21

        def destroy(self, handle):
            self.calls.append(("destroy",))
            return 0

        def last_error(self):
            return "mock error"

    def _run(stub):
        thread = threading.Thread(target=App._tts_worker, args=(stub,), daemon=True)
        thread.start()
        stub._tts_cmds.put(None)
        thread.join(timeout=5)
        assert not thread.is_alive(), "worker 哨兵必须退出"
        messages = []
        while not stub._tts_ui.empty():
            messages.append(stub._tts_ui.get_nowait())
        return messages

    def _stub(tts):
        stub = _types.SimpleNamespace(
            tts=tts, _tts_ui=_queue.Queue(), _tts_cmds=_queue.Queue(),
            _on_tts_event=lambda *a: None, _on_tts_audio=lambda *a: None,
        )
        stub._tts_submit = lambda op, **payload: App._tts_submit(stub, op, **payload)
        return stub

    tts = _Tts()
    stub = _stub(tts)
    audition_request = {"text": "试听文本", "speaker_index": 0,
                        "speed": 50, "volume": 50, "pitch": 50}
    App._tts_submit(stub, "speakers")
    App._tts_submit(stub, "audition", request=dict(audition_request))
    App._tts_submit(stub, "start", request={"text": "你好", "speaker_index": 0})
    App._tts_submit(stub, "play", request={"text": "你好", "speaker_index": 0})
    App._tts_submit(stub, "pause")
    App._tts_submit(stub, "resume")
    App._tts_submit(stub, "stop")
    messages = _run(stub)

    assert tts.calls[0] == ("create", {}), tts.calls
    assert tts.calls[1:] == [
        ("speakers",), ("play", audition_request),
        ("start", {"text": "你好", "speaker_index": 0}),
        ("play", {"text": "你好", "speaker_index": 0}),
        ("pause",), ("resume",), ("stop",),   # Command stop (stub returns -21)
        ("stop",), ("destroy",),               # Cleanup: stop/destroy
    ], tts.calls
    assert not any(call[0] == "audition" for call in tts.calls), \
        "试听必须走 play 路径，不得调用 audition ABI"
    assert callable(tts.event_cb) and callable(tts.audio_cb)
    assert [m["op"] for m in messages] == ["speakers"] + ["done"] * 6, messages
    assert messages[0]["payload"]["speakers"][0]["index"] == 0
    assert [m.get("name") for m in messages[1:]] == [
        "audition", "start", "play", "pause", "resume", "stop"], messages
    assert messages[-1]["rc"] == -21

    # Exception path: start raises → error message; cleanup still does stop/destroy.
    class _BadTts(_Tts):
        def start(self, handle, request):
            raise RuntimeError("boom")

    bad = _BadTts()
    stub = _stub(bad)
    App._tts_submit(stub, "start", request={"text": "x", "speaker_index": 0})
    messages = _run(stub)
    assert messages[0]["op"] == "error" and messages[0]["name"] == "start", messages
    assert "boom" in messages[0]["error"]
    assert ("stop",) in bad.calls and ("destroy",) in bad.calls
    print("[ok] TTS worker（惰性创建/串行命令/回调接线/错误路径收尾）")


def test_tts_audio_callback_dump_gate():
    """Audio callback: only dump sessions accumulate; empty frames/non-dump/no session are dropped; truncated when over limit (no Tk)."""
    import ctypes as _c
    import threading
    import types as _types

    import app as app_module

    from app import App

    session = {"mode": "dump", "frames": [], "bytes": 0}
    stub = _types.SimpleNamespace(_tts_session=session, _tts_io_lock=threading.Lock())
    data = (_c.c_uint8 * 4)(1, 2, 3, 4)
    App._on_tts_audio(stub, data, 4, None)
    assert session["frames"] == [b"\x01\x02\x03\x04"] and session["bytes"] == 4, session

    App._on_tts_audio(stub, data, 0, None)  # size 0: do not accumulate
    assert session["bytes"] == 4

    session["mode"] = "play"
    App._on_tts_audio(stub, data, 4, None)
    assert session["bytes"] == 4, "播放/试听模式不累计落盘帧"

    session["mode"] = "dump"
    stub._tts_session = None
    App._on_tts_audio(stub, data, 4, None)  # No session: silently drop

    stub._tts_session = session
    with unittest.mock.patch.object(app_module, "TTS_DUMP_MAX_BYTES", 6):
        App._on_tts_audio(stub, data, 4, None)  # 4+4 > 6 → truncate
        assert session["truncated"] is True
        assert session["bytes"] == 4 and len(session["frames"]) == 1
        App._on_tts_audio(stub, data, 4, None)  # No further append after truncation
        assert len(session["frames"]) == 1
    print("[ok] TTS 音频回调落盘门控（仅 dump；空帧/非 dump/无会话丢弃；超限截断）")


def test_tts_dump_wav_and_prune():
    """Synthesis dump: tts_<timestamp>.wav 16k/mono/16bit, written in a single pass, keep the most recent 20, hint on empty frames."""
    import os as _os
    import queue as _queue
    import re as _re
    import struct
    import threading
    import types as _types
    import wave as _wave

    from app import App

    with _temp_debug_log() as log_file:
        root = log_file.parent
        from constants import TTS_DUMP_GLOB

        for i in range(21):  # Pre-populate 21 old Demo dumps (increasing mtime)
            path = root / f"tts_20261001_120000_00{i}.wav"
            path.write_bytes(b"x")
            stamp = 1_700_000_000 + i
            _os.utime(path, (stamp, stamp))
        # Self-test evidence must not be trimmed by Demo cleanup even if oldest (glob first char [0-9] excludes tts_selftest_*).
        selftest = root / "tts_selftest_20261001_120000_999.wav"
        selftest.write_bytes(b"x")
        _os.utime(selftest, (1_600_000_000, 1_600_000_000))
        assert TTS_DUMP_GLOB == "tts_[0-9]*.wav", TTS_DUMP_GLOB
        assert not pathlib.Path(selftest.name).match(TTS_DUMP_GLOB), selftest.name
        assert pathlib.Path("tts_20261001_120000_000.wav").match(TTS_DUMP_GLOB)
        payload = struct.pack("<320h", *([100] * 320))
        session = {"mode": "dump", "frames": [payload], "bytes": len(payload)}
        states = []
        stub = _types.SimpleNamespace(
            _tts_session=session, _tts_io_lock=threading.Lock(),
            _lib_log=_queue.Queue(),
            _tts_set_state=lambda state=None, text=None: states.append((state, text)),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)

        App._finish_tts_dump(stub)
        assert session.get("frames") is None, "写出后必须弹出防重复落盘"
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        dumps = [line for line in lines if "dump=" in line]
        assert len(dumps) == 1, lines
        path = pathlib.Path(dumps[0].split("dump=", 1)[1].split(" bytes=")[0])
        assert path.is_absolute() and path.parent == root, path
        assert _re.fullmatch(r"tts_\d{8}_\d{6}_\d{3}\.wav", path.name), path.name
        with _wave.open(str(path), "rb") as wav:
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (
                1, 2, 16000), "TTS WAV 必须 16k/mono/16bit"
            assert wav.getnframes() == 320
        remaining = sorted(p.name for p in root.glob("tts_*.wav"))
        assert len(remaining) == 21, remaining  # 20 Demo dumps + 1 self-test evidence
        assert selftest.name in remaining, "tts_selftest_*.wav 不得被 Demo 裁剪"
        assert len(list(root.glob("tts_[0-9]*.wav"))) == 20, remaining
        assert "tts_20261001_120000_000.wav" not in remaining, "最旧转储必须被裁剪"
        assert "duration=" in dumps[0]
        assert states[-1][0] == "idle" and "合成完成" in states[-1][1], states

        App._finish_tts_dump(stub)  # Already popped: do not write a second file/status
        assert len(states) == 1

        # No audio frames: show a hint and do not dump.
        stub._tts_session = {"mode": "dump", "frames": [], "bytes": 0}
        App._finish_tts_dump(stub)
        assert "未收到音频数据" in states[-1][1], states
        assert len(list(root.glob("tts_[0-9]*.wav"))) == 20
        assert selftest.exists(), "自测留证必须始终保留"
    print("[ok] TTS 合成落盘 WAV（16k/mono/16bit；单次；保留 20 个；空帧提示；自测留证不误删）")


def test_tts_event_state_machine():
    """Event pump: playback_state/complete/error/progress drive the state machine and write the tts log."""
    import queue as _queue
    import types as _types

    from app import App
    from constants import (
        TTS_EVENT_COMPLETE,
        TTS_EVENT_ERROR,
        TTS_EVENT_LOG,
        TTS_EVENT_PLAYBACK_STATE,
        TTS_EVENT_SEGMENT_PROGRESS,
        TTS_STATE_IDLE,
        TTS_STATE_PAUSED,
        TTS_STATE_PLAYING,
    )

    class _Var:
        def __init__(self):
            self.value = ""

        def set(self, value):
            self.value = value

    with _temp_debug_log() as log_file:
        states, dumps = [], []
        stub = _types.SimpleNamespace(
            _tts_events=_queue.Queue(), _tts_session=None, _lib_log=_queue.Queue(),
            tts_progress_var=_Var(),
            _tts_set_state=lambda state=None, text=None: states.append((state, text)),
            _finish_tts_dump=lambda: dumps.append(True),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)

        def push(kind, payload):
            stub._tts_events.put((kind, payload.encode("utf-8")))

        push(TTS_EVENT_PLAYBACK_STATE, '{"action":"playback_state","state":"started"}')
        push(TTS_EVENT_SEGMENT_PROGRESS,
             '{"action":"segment_progress","segment":1,"total":3}')
        push(TTS_EVENT_LOG, '{"action":"log","level":"INFO","data":"x"}')
        App._drain_tts_events(stub)
        assert states[0][0] == TTS_STATE_PLAYING, states
        assert stub.tts_progress_var.value == "分片 1/3"
        assert len(states) == 1, "LOG/进度事件不得改状态"

        push(TTS_EVENT_PLAYBACK_STATE, '{"action":"playback_state","state":"paused"}')
        push(TTS_EVENT_PLAYBACK_STATE, '{"action":"playback_state","state":"resumed"}')
        App._drain_tts_events(stub)
        assert states[1][0] == TTS_STATE_PAUSED and states[2][0] == TTS_STATE_PLAYING

        stub._tts_session = {"mode": "dump"}
        push(TTS_EVENT_COMPLETE, '{"action":"complete","segments":1,"audio_ms":100}')
        App._drain_tts_events(stub)
        assert dumps == [True] and stub._tts_session is None
        assert stub.tts_progress_var.value == ""

        stub.tts_progress_var.set("分片 2/3")
        push(TTS_EVENT_ERROR, '{"action":"error","data":"auth","code":-31}')
        stub._tts_session = {"mode": "play"}
        App._drain_tts_events(stub)
        assert stub._tts_session is None and states[-1][0] == TTS_STATE_IDLE
        assert "auth" in states[-1][1]
        assert stub.tts_progress_var.value == "", "回 Idle 必须清分片进度"

        # Segment errors (other than -31/-32) do not interrupt: only a status line hint, no forced return to Idle.
        push(TTS_EVENT_ERROR, '{"action":"error","data":"segment fail","code":-30}')
        App._drain_tts_events(stub)
        assert states[-1][0] is None and "segment fail" in states[-1][1], states

        lines = [line for line, tag in list(stub._lib_log.queue)]
        assert lines and all("[tts]" in line for line in lines), lines
        assert "playback_state" in log_file.read_text("utf-8")
    print("[ok] TTS 事件状态机（started/paused/resumed/complete/error(-31/-30)/progress）")


def test_tts_ui_drain_results():
    """worker result handling: handle/speaker list/failure code/exception (no Tk stub)."""
    import queue as _queue
    import types as _types

    from app import App
    from constants import TTS_STATE_IDLE

    class _Var:
        def __init__(self):
            self.value = ""

        def set(self, value):
            self.value = value

    speakers = [{"index": 0, "display_name": "小果"}]
    states, renders = [], []
    stub = _types.SimpleNamespace(
        _tts_ui=_queue.Queue(), _tts_speakers=[],
        _tts_session={"mode": "play"}, tts_progress_var=_Var(),
        _refresh_tts_filter_options=lambda: None,
        _render_tts_speakers=lambda: renders.append(True),
        _tts_set_state=lambda state=None, text=None: states.append((state, text)),
    )
    stub._tts_done = lambda msg: App._tts_done(stub, msg)
    stub._tts_ui.put({"op": "speakers", "code": 0,
                      "payload": {"is_local_fallback": True, "speakers": speakers}})
    stub._tts_ui.put({"op": "done", "name": "start", "rc": -13, "last_error": "bad"})
    stub._tts_ui.put({"op": "error", "name": "play", "error": "boom"})
    App._drain_tts_ui(stub)
    assert stub._tts_speakers == speakers and renders == [True]
    assert states[0][0] == TTS_STATE_IDLE
    assert "1 人" in states[0][1] and "内置回退" in states[0][1], states
    assert stub._tts_session is None, "失败必须清会话"
    assert "合成失败" in states[1][1] and "-13" in states[1][1], states
    assert "play 调用异常" in states[2][1] and "boom" in states[2][1], states
    print("[ok] TTS worker 结果落地（发音人/失败码/异常）")


def test_meeting_format_helpers():
    """Meeting page formatting pure functions and constant tables (no Tk)."""
    from constants import (MEETING_EXPORT_GLOB, MEETING_EXPORT_KEEP, MEETING_LANGUAGES,
                           MEETING_ROLE_TYPES, meeting_export_line,
                           meeting_export_line_text, meeting_speaker_text,
                           meeting_time_text)

    assert meeting_time_text(-1) == "00:00"
    assert meeting_time_text(0) == "00:00"
    assert meeting_time_text(61_000) == "01:01"
    assert meeting_time_text(3_599_000) == "59:59"
    assert meeting_time_text(3_600_000) == "60:00"
    assert meeting_speaker_text("2") == "说话人2"
    assert meeting_speaker_text("0") == "说话人0"
    assert meeting_speaker_text(0) == "说话人0"
    assert meeting_speaker_text("") == "说话人"
    assert meeting_speaker_text(None) == "说话人"
    assert meeting_export_line(61_000, "2", "你好") == "[01:01] 说话人2：你好"
    assert meeting_export_line_text("01:01", "说话人2", "你好") == "[01:01] 说话人2：你好"
    # Self-test evidence meeting_selftest_*.txt is not matched by the trimming glob (same convention as TTS_DUMP_GLOB).
    assert MEETING_EXPORT_GLOB == "meeting_[0-9]*.txt", MEETING_EXPORT_GLOB
    assert not pathlib.Path("meeting_selftest_20261001_120000_000.txt").match(MEETING_EXPORT_GLOB)
    assert pathlib.Path("meeting_20261001_120000_000.txt").match(MEETING_EXPORT_GLOB)
    assert MEETING_EXPORT_KEEP == 20
    assert [label for label, _ in MEETING_LANGUAGES] == ["中文", "英语"]
    assert [v for _, v in MEETING_LANGUAGES] == ["cn", "en"]
    assert [label for label, _ in MEETING_ROLE_TYPES] == ["通用", "客服"]
    assert [v for _, v in MEETING_ROLE_TYPES] == [1, 2]
    print("[ok] 会议页格式化纯函数（时间/说话人/导出行）+ 常量表")


def test_meeting_button_states():
    """Meeting control button state machine: idle/running/stopping."""
    from app import (MEETING_STATE_IDLE, MEETING_STATE_RUNNING, MEETING_STATE_STOPPING,
                     meeting_button_states)

    assert meeting_button_states(MEETING_STATE_IDLE) == {
        "start": "normal", "stop": "disabled", "export": "normal"}
    assert meeting_button_states(MEETING_STATE_RUNNING) == {
        "start": "disabled", "stop": "normal", "export": "disabled"}
    assert meeting_button_states(MEETING_STATE_STOPPING) == {
        "start": "disabled", "stop": "disabled", "export": "disabled"}
    print("[ok] 会议按钮状态机（idle/running/stopping）")


def test_meeting_start_guard():
    """Start gating: voice session/device ready/library available; return None when all are met."""
    from app import meeting_start_guard

    assert meeting_start_guard(voice_session=None, device_ready=True,
                               lib_available=True) is None
    assert "语音" in meeting_start_guard(voice_session=object(), device_ready=True,
                                        lib_available=True)
    assert "设备" in meeting_start_guard(voice_session=None, device_ready=False,
                                        lib_available=True)
    assert "库" in meeting_start_guard(voice_session=None, device_ready=True,
                                       lib_available=False)
    print("[ok] 会议开始门禁（语音会话/设备/库）")


def test_meeting_row_from_event():
    """RTASR result message → list row; speaker color tag cycles spk1..spk3 by number."""
    from app import meeting_row_from_event, meeting_speaker_tag

    row = meeting_row_from_event({"spk": "2", "rawText": "你好", "bg": 61000})
    assert row == ("01:01", "说话人2", "你好"), row
    assert meeting_row_from_event({"spk": None, "rawText": "", "bg": 0}) == (
        "00:00", "说话人", ""), meeting_row_from_event({"spk": None, "rawText": "", "bg": 0})
    assert meeting_speaker_tag("说话人1") == "spk1"
    assert meeting_speaker_tag("说话人2") == "spk2"
    assert meeting_speaker_tag("说话人3") == "spk3"
    assert meeting_speaker_tag("说话人4") == "spk1"
    assert meeting_speaker_tag("说话人") == "spk1"
    print("[ok] 会议分段行映射 + 说话人着色 tag")


def test_meeting_export_content():
    """Export content: display-state triples joined by the unified line format; an empty table yields an empty string."""
    from app import meeting_export_text

    rows = [("00:00", "说话人1", "第一段"), ("00:05", "说话人2", "第二段")]
    assert meeting_export_text(rows) == (
        "[00:00] 说话人1：第一段\n[00:05] 说话人2：第二段\n")
    assert meeting_export_text([]) == ""
    print("[ok] 会议导出内容（逐行格式/空表）")


def test_meeting_events_drain():
    """Event pump: result appends a row + statistics; error writes a status line; raw JSON goes to the rtasr log."""
    import queue as _queue
    import types as _types

    from app import App
    from constants import VOICE_EVENT_ERROR, VOICE_EVENT_RESULT

    class _Var:
        def __init__(self, value=""):
            self.value = value

        def set(self, value):
            self.value = value

    with _temp_debug_log():
        rendered, states = [], []
        stub = _types.SimpleNamespace(
            _meeting_events=_queue.Queue(), _meeting_rows=[], _lib_log=_queue.Queue(),
            meeting_stats_var=_Var("段数 0  字数 0"),
            _meeting_append_row=lambda row: rendered.append(row),
            _meeting_set_state=lambda state=None, text=None, error=False: states.append(
                (state, text, error)),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._meeting_refresh_stats = lambda: App._meeting_refresh_stats(stub)
        stub._meeting_events.put((VOICE_EVENT_RESULT,
                                  '{"status":1,"spk":"2","rawText":"你好","bg":61000}'.encode()))
        stub._meeting_events.put((VOICE_EVENT_RESULT,
                                  '{"status":1,"spk":"1","rawText":"见到你","bg":62000}'.encode()))
        stub._meeting_events.put((VOICE_EVENT_ERROR,
                                  '{"data":"结果解析失败","code":-2}'.encode()))
        App._drain_meeting_events(stub)
        expected = [("01:01", "说话人2", "你好"), ("01:02", "说话人1", "见到你")]
        assert rendered == expected, rendered
        assert stub._meeting_rows == expected
        assert stub.meeting_stats_var.value == "段数 2  字数 5", stub.meeting_stats_var.value
        assert states == [(None, "错误: 结果解析失败", True)], states
        tags = [tag for _line, tag in list(stub._lib_log.queue)]
        assert tags == ["log_rtasr"] * 3, tags
        from app import _log_tag_for
        assert _log_tag_for("rtasr") == "log_rtasr"
        assert _log_tag_for("rtasr_err") == "log_rtasr_err"
        assert _log_tag_for("rtasr_api") == "log_rtasr_api"

        # Column routing: rtasr/_err/_api all go to the meeting column, ocr/_api all go to the OCR column,
        # and are not mixed into the voice/synthesis/meeting columns.
        class _Text:
            def __init__(self):
                self.lines = []

            def configure(self, **_kwargs):
                pass

            def insert(self, _index, text, tag=None):
                self.lines.append((text, tag))

            def index(self, _index):
                return "1.0"

            def delete(self, *_args):
                pass

            def see(self, *_args):
                pass

        app_stub = _types.SimpleNamespace(
            _lib_log=_queue.Queue(), voice_log_text=_Text(),
            tts_log_text=_Text(), meeting_log_text=_Text(), ocr_log_text=_Text())
        for name, attr in (("_append_voice_logs", "voice_log_text"),
                           ("_append_tts_logs", "tts_log_text"),
                           ("_append_meeting_logs", "meeting_log_text"),
                           ("_append_ocr_logs", "ocr_log_text")):
            setattr(app_stub, name, lambda entries, _name=name: getattr(App, _name)(
                app_stub, entries))
        app_stub._lib_log.put(("v", "log_api"))
        app_stub._lib_log.put(("t", "log_tts"))
        app_stub._lib_log.put(("re", "log_rtasr_err"))
        app_stub._lib_log.put(("ra", "log_rtasr_api"))
        app_stub._lib_log.put(("r", "log_rtasr"))
        app_stub._lib_log.put(("o", "log_ocr"))
        app_stub._lib_log.put(("oa", "log_ocr_api"))
        App._drain_lib_log(app_stub)
        assert [tag for _text, tag in app_stub.voice_log_text.lines] == ["log_api"]
        assert [tag for _text, tag in app_stub.tts_log_text.lines] == ["log_tts"]
        assert [tag for _text, tag in app_stub.meeting_log_text.lines] == [
            "log_rtasr_err", "log_rtasr_api", "log_rtasr"]
        assert [tag for _text, tag in app_stub.ocr_log_text.lines] == [
            "log_ocr", "log_ocr_api"]
    print("[ok] 会议事件泵（final 渲染/统计/error 状态行/日志路由）")


def test_meeting_events_final_only():
    """Segment list holds only final sub-segments: status=0 (intermediate frame) creates no row and is not counted; status=1 creates a row."""
    import queue as _queue
    import types as _types

    from app import App
    from constants import VOICE_EVENT_RESULT

    class _Var:
        def __init__(self, value=""):
            self.value = value

        def set(self, value):
            self.value = value

    with _temp_debug_log():
        rendered = []
        stub = _types.SimpleNamespace(
            _meeting_events=_queue.Queue(), _meeting_rows=[], _lib_log=_queue.Queue(),
            meeting_stats_var=_Var("段数 0  字数 0"), meeting_state_var=_Var(),
            _meeting_append_row=lambda row: rendered.append(row),
        )
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)
        stub._meeting_refresh_stats = lambda: App._meeting_refresh_stats(stub)
        stub._meeting_events.put((VOICE_EVENT_RESULT,
                                  '{"status":0,"spk":"1","rawText":"中","bg":60000}'.encode()))
        App._drain_meeting_events(stub)
        assert rendered == [] and stub._meeting_rows == [], (rendered, stub._meeting_rows)
        assert stub.meeting_stats_var.value == "段数 0  字数 0", stub.meeting_stats_var.value
        stub._meeting_events.put((VOICE_EVENT_RESULT,
                                  '{"status":1,"spk":"1","rawText":"中","bg":60000}'.encode()))
        App._drain_meeting_events(stub)
        assert rendered == [("01:00", "说话人1", "中")], rendered
        assert stub.meeting_stats_var.value == "段数 1  字数 1", stub.meeting_stats_var.value
    print("[ok] 会议分段仅收 final 子段（status=0 中间帧忽略）")


def test_meeting_stop_idempotent():
    """A second stop (clicked again while stopping) is not enqueued again: the worker is locked so no second destroy occurs (prevents UAF)."""
    import types as _types

    from app import MEETING_STATE_STOPPING, App

    submitted, states = [], []
    session = {"addr": "dev-1", "handle": 7}
    stub = _types.SimpleNamespace(
        _meeting_session=session,
        _meeting_set_state=lambda state=None, text=None: states.append((state, text)),
    )
    stub._meeting_submit = lambda op, **payload: submitted.append((op, payload))
    App._meeting_stop(stub)
    App._meeting_stop(stub)
    assert session["finishing"] is True
    assert len(submitted) == 1 and submitted[0][0] == "stop", submitted
    assert submitted[0][1]["session"] is session
    assert states == [(MEETING_STATE_STOPPING, None)], states
    print("[ok] 会议 stop 幂等（二次点击不重复入队/不产生二次 destroy）")


def test_meeting_close_during_pending_start_waits():
    """Closing the window during an in-flight start: first wait for the worker ack (_wait_meeting_stopped), then dm.stop/destroy."""
    import queue as _queue
    import types as _types

    from app import App

    order = []
    stub = _types.SimpleNamespace(
        _meeting_closed=False, _meeting_pending_start=True,
        _meeting_pending_addr="dev-1", _meeting_abort_pending=False,
        _meeting_session=None, _meeting_ui=_queue.Queue(),
        _voice_session=None, _cloud_thread=None, _tts_thread=None,
        _ocr_thread=None,
        handle=1, _queue_lib_log=lambda source, text: None,
    )

    class _Dm:
        def stop(self, handle):
            order.append("dm.stop")

        def destroy(self, handle):
            order.append("dm.destroy")

    stub.dm = _Dm()
    stub._cancel_watch = lambda: None
    stub._meeting_stop = lambda: order.append("meeting_stop")

    def _handle(msg):
        order.append("reply")
        stub._meeting_pending_start = False

    stub._handle_meeting_ui = _handle
    stub._wait_meeting_stopped = lambda timeout: App._wait_meeting_stopped(stub, timeout)
    stub.destroy = lambda: order.append("tk.destroy")
    stub._meeting_ui.put({"op": "error", "name": "start", "error": "closed"})
    App._on_close(stub)
    assert stub._meeting_closed is True
    assert order == ["meeting_stop", "reply", "dm.stop", "dm.destroy", "tk.destroy"], order
    print("[ok] 在途 start 关窗顺序（等回执 → dm.stop/destroy → Tk destroy）")


def test_meeting_start_capture_rejects_after_closed():
    """After the window closes, the capture seam is rejected: dm.start_record is no longer called (prevents UAF on a destroyed handle)."""
    import types as _types

    from app import App

    class _Dm:
        def start_record(self, handle, addr):
            raise AssertionError("closed 后不得调 dm.start_record")

    stub = _types.SimpleNamespace(
        _meeting_closed=True, dm=_Dm(), handle=1,
        _queue_lib_log=lambda source, text: None)
    assert App._meeting_start_capture(stub, "dev-1", "mic") == -1
    print("[ok] 关窗后采集拒绝（dm.start_record 不再下发）")


def test_meeting_start_capture_raises_rolls_back():
    """Capture seam exception: the worker rolls back by destroying the engine session; after the ack the state returns to Idle."""
    import queue as _queue
    import threading
    import types as _types

    from app import MEETING_STATE_IDLE, App

    class _Voice:
        def __init__(self):
            self.calls = []

        def create(self, kind, config, cb, user=None):
            self.calls.append("create")
            return _types.SimpleNamespace(value=7)

        def start(self, kind, handle):
            self.calls.append("start")
            return 0

        def destroy(self, kind, handle):
            self.calls.append("destroy")
            return 0

        def last_error(self):
            return "mock"

    def _raise(addr, source):
        raise RuntimeError("dm boom")

    voice = _Voice()
    states = []
    stub = _types.SimpleNamespace(
        voice=voice, _meeting_cmds=_queue.Queue(), _meeting_ui=_queue.Queue(),
        _voice_io_lock=threading.Lock(),
        _on_meeting_event=lambda *args: None,
        _meeting_start_capture=_raise,
        _meeting_session=None, _meeting_pending_start=True,
        _meeting_pending_addr="dev-1",
        _meeting_set_state=lambda state=None, text=None, error=False: states.append(
            (state, text)),
    )
    stub._queue_lib_log = lambda source, text: None
    stub._rollback_meeting_engine = (
        lambda handle: App._rollback_meeting_engine(stub, handle))
    stub._handle_meeting_ui = lambda msg: App._handle_meeting_ui(stub, msg)
    thread = threading.Thread(target=App._meeting_worker, args=(stub,), daemon=True)
    thread.start()
    stub._meeting_cmds.put({"op": "start", "addr": "dev-1", "source": "mic",
                            "language": "cn", "role_type": 1})
    msg = stub._meeting_ui.get(timeout=5)
    assert voice.calls == ["create", "start", "destroy"], voice.calls
    assert msg["op"] == "error" and msg["name"] == "start", msg
    assert "dm boom" in msg["error"]
    App._handle_meeting_ui(stub, msg)
    assert stub._meeting_pending_start is False
    assert states[-1][0] == MEETING_STATE_IDLE and "dm boom" in states[-1][1], states
    print("[ok] 采集异常回滚（destroy 引擎 + 回执回 Idle）")


def test_meeting_export_writes_and_prunes():
    """Export: writes logs/meeting_<timestamp>.txt; an empty table shows a notice and writes no file; prune keeps the most recent N."""
    import types as _types
    import unittest.mock as _mock

    import app as app_module
    from app import App

    class _Var:
        def __init__(self, value=""):
            self.value = value

        def set(self, value):
            self.value = value

    with _temp_debug_log() as log_file:
        log_dir = log_file.parent
        states = []
        stub = _types.SimpleNamespace(
            _meeting_rows=[], meeting_state_var=_Var(),
            _queue_lib_log=lambda source, text: None,
        )
        stub._meeting_set_state = (
            lambda state=None, text=None, error=False: states.append((state, text)))
        App._meeting_export(stub)
        assert states[-1][1] == "暂无可导出分段", states
        assert not list(log_dir.glob("meeting_[0-9]*.txt"))

        stub._meeting_rows = [("00:00", "说话人1", "第一段"),
                              ("00:05", "说话人2", "第二段")]
        old1 = log_dir / "meeting_20200101_000000_000.txt"
        old2 = log_dir / "meeting_20200101_000001_000.txt"
        for path, mtime in ((old1, 1000.0), (old2, 2000.0)):
            path.write_text("old\n", encoding="utf-8")
            os.utime(path, (mtime, mtime))
        with _mock.patch.object(app_module, "MEETING_EXPORT_KEEP", 2):
            App._meeting_export(stub)
        files = sorted(p.name for p in log_dir.glob("meeting_[0-9]*.txt"))
        assert len(files) == 2 and old1.name not in files, files
        exported = [p for p in log_dir.glob("meeting_[0-9]*.txt")
                    if p.name not in (old1.name, old2.name)]
        assert len(exported) == 1, files
        assert exported[0].read_text("utf-8") == (
            "[00:00] 说话人1：第一段\n[00:05] 说话人2：第二段\n")
        assert "已导出 2 段" in states[-1][1], states
    print("[ok] 会议导出（时间戳命名/空表提示/prune 保留最近）")


def test_meeting_tick_generation_stops_stale_chain():
    """Timer generation: ticks from an old generation do not refresh or reschedule; the current generation refreshes normally and schedules the next tick."""
    import types as _types

    from app import MEETING_STATE_RUNNING, MEETING_TICK_MS, App

    class _Var:
        def __init__(self, value=""):
            self.value = value

        def set(self, value):
            self.value = value

    jobs = []
    stub = _types.SimpleNamespace(
        _meeting_state=MEETING_STATE_RUNNING, _meeting_started=0.0,
        _meeting_tick_gen=2, meeting_timer_var=_Var("00:00"),
        after=lambda ms, fn: jobs.append((ms, fn)),
    )
    stub._meeting_tick = lambda generation=None: App._meeting_tick(stub, generation)
    App._meeting_tick(stub, 1)  # Old generation (queued before restart): no refresh, no reschedule
    assert jobs == [] and stub.meeting_timer_var.value == "00:00"
    App._meeting_tick(stub)  # Current generation: refresh and schedule the next
    assert jobs and jobs[0][0] == MEETING_TICK_MS, jobs
    assert stub.meeting_timer_var.value != "00:00"
    print("[ok] 会议计时代际（旧链不续期/当前代际排下一 tick）")


def test_meeting_worker_pipeline():
    """worker: create("rtasr",{language,role_type}) → start → capture seam; stop performs the three-step teardown."""
    import queue as _queue
    import threading
    import types as _types

    from app import App

    class _Voice:
        def __init__(self, start_rc=0):
            self.calls = []
            self.event_cb = None
            self.start_rc = start_rc

        def create(self, kind, config, cb, user=None):
            self.calls.append(("create", kind, config))
            self.event_cb = cb
            return _types.SimpleNamespace(value=7)

        def start(self, kind, handle):
            self.calls.append(("start", kind))
            return self.start_rc

        def end(self, kind, handle):
            self.calls.append(("end", kind))
            return 0

        def stop(self, kind, handle):
            self.calls.append(("stop", kind))
            return -21

        def destroy(self, kind, handle):
            self.calls.append(("destroy", kind))
            return 0

        def last_error(self):
            return "mock error"

    def _stub(voice, captured):
        stub = _types.SimpleNamespace(
            voice=voice, _meeting_cmds=_queue.Queue(), _meeting_ui=_queue.Queue(),
            _voice_io_lock=threading.Lock(),
            _on_meeting_event=lambda *args: None,
            _meeting_start_capture=(
                lambda addr, source: captured.append(
                    ("capture-start", addr, source)) or 0),
            _meeting_stop_capture=lambda addr: captured.append(("capture-stop", addr)),
        )
        stub._queue_lib_log = lambda source, text: None
        stub._rollback_meeting_engine = (
            lambda handle: App._rollback_meeting_engine(stub, handle))
        return stub

    def _drive(stub, cmds):
        thread = threading.Thread(target=App._meeting_worker, args=(stub,), daemon=True)
        thread.start()
        for cmd in cmds:
            stub._meeting_cmds.put(cmd)
        return [stub._meeting_ui.get(timeout=5) for _ in cmds]

    voice = _Voice()
    captured = []
    stub = _stub(voice, captured)
    messages = _drive(stub, [{"op": "start", "addr": "dev-1", "source": "mic",
                              "language": "en", "role_type": 2}])
    assert voice.calls == [("create", "rtasr", {"language": "en", "role_type": 2}),
                           ("start", "rtasr")], voice.calls
    assert callable(voice.event_cb)
    assert captured == [("capture-start", "dev-1", "mic")], captured
    assert messages[0]["op"] == "started", messages
    session = messages[0]["session"]
    assert session["addr"] == "dev-1" and session["handle"].value == 7
    assert session["language"] == "en" and session["role_type"] == 2

    stopped = dict(session, finishing=True)
    messages = _drive(stub, [{"op": "stop", "session": stopped}])
    assert voice.calls[-3:] == [("end", "rtasr"), ("stop", "rtasr"),
                                ("destroy", "rtasr")], voice.calls
    assert messages[0]["op"] == "stopped", messages
    assert messages[0]["rcs"] == {"end": 0, "stop": -21, "destroy": 0}, messages

    # Engine start failure (rc != 0): destroy rollback + error ack; recording must not start.
    bad_voice = _Voice(start_rc=-13)
    captured = []
    stub = _stub(bad_voice, captured)
    messages = _drive(stub, [{"op": "start", "addr": "dev-1",
                              "language": "cn", "role_type": 1}])
    assert bad_voice.calls[-1] == ("destroy", "rtasr"), bad_voice.calls
    assert captured == [], captured
    assert messages[0]["op"] == "error" and messages[0]["name"] == "start", messages
    assert "mock error" in messages[0]["error"]
    print("[ok] 会议 worker（create 配置/采集接缝/stop 三连/失败回滚）")


def test_meeting_ui_drain_results():
    """Worker result handling: started sets Running and starts the table; stopped stops recording and returns to Idle; abort skips stopping recording."""
    import queue as _queue
    import types as _types

    from app import (MEETING_STATE_IDLE, MEETING_STATE_RUNNING,
                     MEETING_STATE_STOPPING, App)

    class _Var:
        def __init__(self):
            self.value = ""

        def set(self, value):
            self.value = value

    stopped_addrs, ticks, states, submitted = [], [], [], []
    stub = _types.SimpleNamespace(
        _meeting_ui=_queue.Queue(), _meeting_session=None, _meeting_started=0.0,
        _meeting_closed=False, _meeting_pending_start=False,
        _meeting_pending_addr=None, _meeting_abort_pending=False,
        meeting_timer_var=_Var(),
        _meeting_set_state=lambda state=None, text=None, error=False: states.append(
            (state, text)),
        _meeting_stop_capture=lambda addr: stopped_addrs.append(addr),
        _meeting_tick=lambda: ticks.append(True),
        _queue_lib_log=lambda source, text: None,
    )
    stub._meeting_submit = lambda op, **payload: submitted.append((op, payload))
    stub._handle_meeting_ui = lambda msg: App._handle_meeting_ui(stub, msg)
    session = {"addr": "dev-1", "language": "cn", "role_type": 1, "handle": 7,
               "started": 123.0, "put_err": 0}
    stub._meeting_pending_start = True
    stub._meeting_pending_addr = "dev-1"
    stub._meeting_ui.put({"op": "started", "session": session})
    App._drain_meeting_ui(stub)
    assert stub._meeting_session is session
    assert stub._meeting_pending_start is False and stub._meeting_pending_addr is None
    assert states[-1][0] == MEETING_STATE_RUNNING, states
    assert stub.meeting_timer_var.value == "00:00"
    assert ticks == [True]

    session["finishing"] = True
    stub._meeting_ui.put({"op": "stopped", "session": session,
                          "rcs": {"end": 0, "stop": -21, "destroy": 0}})
    App._drain_meeting_ui(stub)
    assert stub._meeting_session is None
    assert stopped_addrs == ["dev-1"], stopped_addrs
    assert states[-1][0] == MEETING_STATE_IDLE and "已停止" in states[-1][1], states

    # abort (device disconnect): skip dm.stop_record.
    aborted = dict(session, abort=True)
    stub._meeting_session = aborted
    stub._meeting_ui.put({"op": "stopped", "session": aborted, "rcs": {}})
    App._drain_meeting_ui(stub)
    assert stub._meeting_session is None and stopped_addrs == ["dev-1"], stopped_addrs

    stub._meeting_ui.put({"op": "error", "name": "start", "error": "boom"})
    App._drain_meeting_ui(stub)
    assert stub._meeting_session is None
    assert states[-1][0] == MEETING_STATE_IDLE and "boom" in states[-1][1], states

    # Device disconnected during an in-flight start (abort already set): a late started ack finishes directly without entering Running.
    late = dict(session, finishing=False)
    late.pop("abort", None)
    stub._meeting_pending_start = True
    stub._meeting_abort_pending = True
    stub._meeting_ui.put({"op": "started", "session": late})
    App._drain_meeting_ui(stub)
    assert stub._meeting_pending_start is False
    assert late.get("finishing") is True and late.get("abort") is True, late
    assert submitted and submitted[-1][0] == "stop", submitted
    assert submitted[-1][1]["session"] is late
    assert stub._meeting_session is late
    assert states[-1][0] == MEETING_STATE_STOPPING, states
    print("[ok] 会议 worker 结果落地（Running/停止停录音/abort 跳过/error 回 Idle/迟到 abort）")


def test_meeting_connection_lost_abort():
    """Device disconnect: the matching meeting session is marked abort and teardown is submitted (skipping dm.stop_record)."""
    import types as _types

    from app import App
    from constants import EVENT_DISCONNECT

    submitted = []
    meeting = {"addr": "3#aabbcc", "handle": 7}
    stub = _types.SimpleNamespace(
        _meeting_session=meeting, voice=object(),
        _meeting_set_state=lambda *a, **k: None,
    )
    stub._meeting_submit = lambda op, **payload: submitted.append((op, payload))
    App._on_meeting_connection_lost(stub, EVENT_DISCONNECT, "3",
                                    b'{"mac":"aabbcc"}')
    assert meeting.get("abort") is True and meeting.get("finishing") is True, meeting
    assert submitted and submitted[0][0] == "stop", submitted
    assert submitted[0][1]["session"] is meeting

    # In-flight start (no session): a matching device disconnect sets the abort flag (finish directly after the worker ack).
    pending = _types.SimpleNamespace(
        _meeting_session=None, _meeting_pending_start=True,
        _meeting_pending_addr="3#aabbcc", _meeting_abort_pending=False)
    App._on_meeting_connection_lost(pending, EVENT_DISCONNECT, "3",
                                    b'{"mac":"aabbcc"}')
    assert pending._meeting_abort_pending is True
    # Disconnects of non-matching devices must not set abort.
    pending._meeting_abort_pending = False
    App._on_meeting_connection_lost(pending, EVENT_DISCONNECT, "9",
                                    b'{"mac":"aabbcc"}')
    assert pending._meeting_abort_pending is False
    print("[ok] 会议设备断开 abort（会话 + 在途 start 标记，跳过 dm.stop_record）")


def test_meeting_voice_key_mutex():
    """No Tk: while a meeting session is running, a voice key down is rejected and a meeting-busy log is written."""
    from app import App

    with _temp_debug_log():
        stub, records = _voice_key_stub()
        states = []
        stub._voice_set_state = lambda *args, **kwargs: states.append((args, kwargs))
        stub._meeting_session = {"addr": "dev-1", "handle": 1}
        App._on_voice_key(stub, "dev-1", 2, True)
        assert stub._voice_session is None, "会议运行中不得开启语音会话"
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert any("skip: meeting-busy" in line for line in lines), lines
        assert states == [(("会议转写中，请先停止会议转写",), {})], states

        # An in-flight start (session not ready) also rejects the key press: device recording is already being established.
        stub._meeting_session = None
        stub._meeting_pending_start = True
        App._on_voice_key(stub, "dev-1", 2, True)
        assert stub._voice_session is None, "在途 start 期间不得开启语音会话"
        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert sum("skip: meeting-busy" in line for line in lines) == 2, lines
        assert states[-1] == (("会议转写中，请先停止会议转写",), {}), states
    print("[ok] 会议/语音按键互斥（运行中 + 在途 start 均 meeting-busy 拒绝）")


def test_meeting_selftest_gates():
    """Meeting selftest pure functions: all gates pass / stop timeout and error codes / export exception / parameter validation / error code classification."""
    import selftest_meeting_flow as selftest

    def stats(**overrides):
        base = {
            "start_rc": 0, "stop_rc": 0, "stop_seconds": 0.5,
            "finals": [{"bg": 61_000, "spk": "2", "rawText": "你好"}],
            "put_audio_errors": [], "cleanup_errors": [],
        }
        base.update(overrides)
        return base

    def gate(gates, keyword):
        return next(item for item in gates if keyword in item[0])

    with tempfile.TemporaryDirectory() as tmp:
        out_dir = pathlib.Path(tmp)
        ok_stats = stats()
        path, content, error = selftest.write_export(ok_stats["finals"], out_dir)
        assert error is None and path is not None
        assert content == "[01:01] 说话人2：你好\n", content

        gates = selftest.meeting_gates(ok_stats, path, content, error)
        assert len(gates) == 6, gates
        assert all(passed for _, passed, _ in gates), gates

        assert gate(selftest.meeting_gates(
            stats(stop_seconds=5.01), path, content, error), "stop")[1] is False
        assert gate(selftest.meeting_gates(
            stats(stop_rc=-12, stop_seconds=0.1), path, content, error),
            "stop")[1] is False
        assert gate(selftest.meeting_gates(
            ok_stats, path, content + "[00:01] 说话人1：多余\n", error),
            "导出")[1] is False
        assert gate(selftest.meeting_gates(
            ok_stats, out_dir / "missing" / "x.txt", content, "disk full"),
            "导出")[1] is False
        assert gate(selftest.meeting_gates(
            stats(put_audio_errors=[-20]), path, content, error),
            "put_audio")[1] is False
        assert gate(selftest.meeting_gates(
            stats(cleanup_errors=["rtasr stop: x"]), path, content, error),
            "清理")[1] is False

    # Empty finals: nothing is written to disk (no leftover empty file); the export gate stays failing.
    with tempfile.TemporaryDirectory() as tmp:
        empty_dir = pathlib.Path(tmp)
        empty_path, empty_content, empty_error = selftest.write_export([], empty_dir)
        assert empty_path is None and empty_content == "" and empty_error is None
        assert not list(empty_dir.glob("meeting_selftest_*.txt"))
        empty_gates = selftest.meeting_gates(stats(finals=[]), empty_path,
                                             empty_content, empty_error)
        assert gate(empty_gates, "导出")[1] is False
        assert gate(empty_gates, "final")[1] is False

    # Valid parameters pass; invalid language/role-type/seconds are rejected (exit 1 is handled by main).
    assert selftest.validate_args(
        selftest.parse_args(["--language", "cn", "--role-type", "1"])) is None
    assert selftest.validate_args(selftest.parse_args(["--language", "xx"])) is not None
    assert selftest.validate_args(selftest.parse_args(["--role-type", "9"])) is not None
    assert selftest.validate_args(selftest.parse_args(["--seconds", "0"])) is not None

    # Error code classification and final line format (constants as the single source of truth).
    assert "NOT_STARTED" in selftest.classify(-21)
    assert "NETWORK" in selftest.classify(-30)
    assert "DEVICE" in selftest.classify(-31)
    assert selftest.classify(-7) == "rc=-7"
    assert selftest.final_line(
        {"bg": 61_000, "spk": "2", "rawText": "你好"}) == "[01:01] 说话人2：你好"
    print("[ok] 会议自测门禁/参数校验/错误码分类/导出空列表不落盘")


def test_ocr_mode_helpers():
    """OCR mode/button-state pure functions: target language is enabled only for translation; cancel only while a document run is active; export requires table results."""
    from app import ocr_button_states, ocr_mode_enabled
    from constants import (
        OCR_MODE_DOCUMENT,
        OCR_MODE_GENERAL,
        OCR_MODE_TABLE,
        OCR_MODE_TRANSLATE,
        OCR_STATE_CANCELLING,
        OCR_STATE_IDLE,
        OCR_STATE_RUNNING,
    )

    assert ocr_mode_enabled(OCR_MODE_TRANSLATE) == {
        "translate_target": True, "export": False}
    assert ocr_mode_enabled(OCR_MODE_TABLE) == {
        "translate_target": False, "export": True}
    assert ocr_mode_enabled(OCR_MODE_GENERAL) == {
        "translate_target": False, "export": False}

    idle = ocr_button_states(OCR_STATE_IDLE, False, OCR_MODE_GENERAL)
    assert idle == {"choose": "normal", "start": "disabled",
                    "cancel": "disabled", "export": "disabled"}, idle
    picked = ocr_button_states(OCR_STATE_IDLE, True, OCR_MODE_GENERAL)
    assert picked["start"] == "normal" and picked["choose"] == "normal"

    running_doc = ocr_button_states(OCR_STATE_RUNNING, True, OCR_MODE_DOCUMENT)
    assert running_doc["cancel"] == "normal"
    assert running_doc["start"] == running_doc["choose"] == "disabled"
    assert ocr_button_states(
        OCR_STATE_CANCELLING, True, OCR_MODE_DOCUMENT)["cancel"] == "disabled"
    assert ocr_button_states(
        OCR_STATE_RUNNING, True, OCR_MODE_GENERAL)["cancel"] == "disabled"

    assert ocr_button_states(
        OCR_STATE_IDLE, True, OCR_MODE_TABLE, has_table=True)["export"] == "normal"
    assert ocr_button_states(
        OCR_STATE_IDLE, True, OCR_MODE_TABLE)["export"] == "disabled"
    assert ocr_button_states(
        OCR_STATE_IDLE, True, OCR_MODE_GENERAL, has_table=True)["export"] == "disabled"
    print("[ok] OCR 模式/按钮状态纯函数（目标语言/取消/导出）")


def test_ocr_result_formatting():
    """OCR result formatting: general paragraphs / translate pairs (including 2D arrays) / table rows / document items."""
    from app import (
        image_magic_format,
        ocr_document_items,
        ocr_document_progress_text,
        ocr_general_paragraphs,
        ocr_table_rows,
        ocr_translate_pairs,
    )

    payload = {"text": "全文", "paragraphs": [{"text": "第一段"}, {"text": "第二段"}]}
    assert ocr_general_paragraphs(payload) == ["第一段", "第二段"]
    assert ocr_general_paragraphs({"text": "整段"}) == ["整段"]
    assert ocr_general_paragraphs({"text": ""}) == []
    assert ocr_general_paragraphs({"paragraphs": [{"text": None}]}) == [""]
    assert ocr_general_paragraphs(None) == []
    assert ocr_general_paragraphs("junk") == []

    pairs = ocr_translate_pairs({"items": [
        {"text": "你好", "translate": "hello"},
        {"text": [["甲", "乙"], ["丙"]], "translate": ""},
        "junk", {"translate": "orphan"},
    ]})
    assert pairs == [("你好", "hello"), ("甲 乙\n丙", ""), ("", "orphan")], pairs
    assert ocr_translate_pairs({}) == []
    assert ocr_translate_pairs(None) == []

    rows = ocr_table_rows({"cells": [
        {"text": "A", "table_index": 0, "row": 1, "col": 2},
        {"text": "B", "table_index": 0},
        "junk",
    ]})
    assert rows == [("0", "1", "2", "A"), ("0", "-", "-", "B")], rows
    assert ocr_table_rows(None) == []

    page = {"data": {"page": 2, "total": 3, "items": [{"text": "行1"}, {"text": None}]}}
    assert ocr_document_items(page) == ["行1", ""]
    assert ocr_document_items({}) == []
    assert ocr_document_progress_text(2, 3) == "第 2/3 页"
    assert ocr_document_progress_text(None, None) == "第 ?/? 页"

    assert image_magic_format(b"\x89PNG\r\n\x1a\n" + b"x" * 8) == "png"
    assert image_magic_format(b"\xff\xd8\xff\xe0") == "jpg"
    assert image_magic_format(b"GIF89a") == "gif"
    assert image_magic_format(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"
    assert image_magic_format(b"\x00\x01\x02") == "未知"
    print("[ok] OCR 结果格式化（段落/配对/表格行/文档 items/魔数）")


def test_ocr_export_name_and_glob():
    """Export filename/glob: ocr_table_<timestamp>.xlsx matches the prune glob; selftest evidence is not deleted by mistake."""
    import base64 as _base64
    import re as _re

    from app import ocr_excel_bytes, ocr_table_export_name
    from constants import OCR_TABLE_EXPORT_GLOB

    name = ocr_table_export_name(1_700_000_000.123)
    assert _re.fullmatch(r"ocr_table_\d{8}_\d{6}_123\.xlsx", name), name
    assert pathlib.Path(name).match(OCR_TABLE_EXPORT_GLOB)
    assert pathlib.Path("ocr_table_20261014_120000_000.xlsx").match(
        OCR_TABLE_EXPORT_GLOB)
    assert not pathlib.Path("ocr_selftest_20261014_120000_000.xlsx").match(
        OCR_TABLE_EXPORT_GLOB)

    assert ocr_excel_bytes("UEsDBA==") == b"PK\x03\x04"
    assert ocr_excel_bytes(_base64.b64encode(b"PK\x03\x04").decode()) == b"PK\x03\x04"
    assert ocr_excel_bytes(
        "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;"
        "base64,UEsDBA==") == b"PK\x03\x04"
    assert ocr_excel_bytes("") == b""
    assert ocr_excel_bytes(None) == b""
    try:
        ocr_excel_bytes("not-base64!")
    except ValueError:
        pass
    else:
        raise AssertionError("非法 base64 必须抛 ValueError")

    # Disk-write validation (minimal reproduction of the Demo export; tempfile isolation avoids polluting the repository).
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / name
        path.write_bytes(ocr_excel_bytes("UEsDBA=="))
        assert path.read_bytes() == b"PK\x03\x04"
    print("[ok] OCR 导出文件名/glob/Excel base64 解码")


def test_ocr_worker_pipeline():
    """worker: synchronous three modes run serially; the document handle is created lazily / start / cancel; teardown destroys it."""
    import queue as _queue
    import threading
    import types as _types

    from app import App

    class _Ocr:
        def __init__(self):
            self.calls = []
            self.event_cb = None

        def general(self, request):
            self.calls.append(("general", request))
            return 0, {"text": "你好"}

        def translate(self, request):
            self.calls.append(("translate", request))
            return 0, {"items": [{"text": "a", "translate": "b"}]}

        def table(self, request):
            self.calls.append(("table", request))
            return 0, {"cells": [], "excel_base64": "UEsDBA=="}

        def document_create(self, cb):
            self.calls.append(("document_create",))
            self.event_cb = cb
            return _types.SimpleNamespace(value=9)

        def document_start(self, handle, request):
            self.calls.append(("document_start", request))
            return 0

        def document_cancel(self, handle):
            self.calls.append(("document_cancel",))
            return 0

        def document_destroy(self, handle):
            self.calls.append(("document_destroy",))
            return 0

        def last_error(self):
            return "mock error"

    def _run(stub):
        thread = threading.Thread(target=App._ocr_worker, args=(stub,), daemon=True)
        thread.start()
        stub._ocr_cmds.put(None)
        thread.join(timeout=5)
        assert not thread.is_alive(), "worker 哨兵必须退出"
        messages = []
        while not stub._ocr_ui.empty():
            messages.append(stub._ocr_ui.get_nowait())
        return messages

    def _stub(ocr):
        stub = _types.SimpleNamespace(
            ocr=ocr, _ocr_ui=_queue.Queue(), _ocr_cmds=_queue.Queue(),
            _ocr_thread=None, _on_ocr_event=lambda *a: None,
        )
        stub._start_ocr_worker = lambda: None  # The thread is started explicitly by _run
        stub._ocr_submit = lambda op, **payload: App._ocr_submit(stub, op, **payload)
        return stub

    ocr = _Ocr()
    stub = _stub(ocr)
    App._ocr_submit(stub, "run", mode="general",
                    request={"image_path": "/tmp/a.png"})
    App._ocr_submit(stub, "run", mode="translate",
                    request={"images": [{"image_path": "/tmp/a.png"}], "t_to": "cn"})
    App._ocr_submit(stub, "run", mode="table",
                    request={"image_path": "/tmp/a.png"})
    App._ocr_submit(stub, "run", mode="document",
                    request={"images": [{"image_path": "/tmp/a.png"}]})
    App._ocr_submit(stub, "cancel")
    App._ocr_submit(stub, "run", mode="document",
                    request={"images": [{"image_path": "/tmp/a.png"}]})
    messages = _run(stub)

    assert ocr.calls == [
        ("general", {"image_path": "/tmp/a.png"}),
        ("translate", {"images": [{"image_path": "/tmp/a.png"}], "t_to": "cn"}),
        ("table", {"image_path": "/tmp/a.png"}),
        ("document_create",),
        ("document_start", {"images": [{"image_path": "/tmp/a.png"}]}),
        ("document_cancel",),
        ("document_start", {"images": [{"image_path": "/tmp/a.png"}]}),
        ("document_destroy",),  # Sentinel teardown (the handle is created lazily, only once)
    ], ocr.calls
    assert [m["op"] for m in messages] == [
        "result", "result", "result", "document_started",
        "cancel_done", "document_started"], messages
    assert messages[0]["mode"] == "general" and messages[0]["code"] == 0
    assert messages[0]["payload"] == {"text": "你好"}
    assert messages[1]["payload"]["items"][0]["translate"] == "b"
    assert messages[2]["payload"]["excel_base64"] == "UEsDBA=="
    assert messages[3]["rc"] == 0 and messages[4]["rc"] == 0
    assert callable(ocr.event_cb)

    # cancel precedes any document command: with no handle it returns -21 and does not call document_cancel/destroy.
    empty = _Ocr()
    stub = _stub(empty)
    App._ocr_submit(stub, "cancel")
    messages = _run(stub)
    assert messages[0]["op"] == "cancel_done" and messages[0]["rc"] == -21, messages
    assert ("document_cancel",) not in empty.calls
    assert ("document_destroy",) not in empty.calls

    # Exception path: general raises → error message; teardown with no document handle does not destroy.
    class _BadOcr(_Ocr):
        def general(self, request):
            raise RuntimeError("boom")

    bad = _BadOcr()
    stub = _stub(bad)
    App._ocr_submit(stub, "run", mode="general",
                    request={"image_path": "/tmp/a.png"})
    messages = _run(stub)
    assert messages[0]["op"] == "error" and "boom" in messages[0]["error"], messages
    assert ("document_destroy",) not in bad.calls
    print("[ok] OCR worker（同步三模式/文档句柄惰性创建/取消/收尾 destroy/异常）")


def test_ocr_events_and_results():
    """Event pump: renders document page/complete/error; sync result handling and failure classification (no Tk stub)."""
    import queue as _queue
    import types as _types

    from app import App
    from constants import (
        OCR_EVENT_COMPLETE,
        OCR_EVENT_ERROR,
        OCR_EVENT_PAGE,
        OCR_STATE_CANCELLING,
        OCR_STATE_IDLE,
    )

    class _Var:
        def __init__(self):
            self.value = ""

        def set(self, value):
            self.value = value

    with _temp_debug_log():
        states, rows = [], []
        stub = _types.SimpleNamespace(
            _ocr_events=_queue.Queue(), _ocr_session={"mode": "document"},
            _lib_log=_queue.Queue(),
            _ocr_document_pages=0, _ocr_document_item_count=0,
            ocr_document_progress_var=_Var(),
            _ocr_set_state=lambda state=None, text=None, error=False: states.append(
                (state, text, error)),
        )

        def append_row(page, text):
            rows.append((page, text))
            stub._ocr_document_item_count += 1

        stub._ocr_append_document_row = append_row
        stub._queue_lib_log = lambda source, text: App._queue_lib_log(stub, source, text)

        def push(kind, payload):
            stub._ocr_events.put((kind, payload.encode("utf-8")))

        push(OCR_EVENT_PAGE, '{"action":"page","data":{"page":1,"total":2,'
                             '"items":[{"text":"甲"},{"text":"乙"}]}}')
        App._drain_ocr_events(stub)
        assert rows == [(1, "甲"), (1, "乙")], rows
        assert stub.ocr_document_progress_var.value == "第 1/2 页"
        assert stub._ocr_document_item_count == 2
        assert stub._ocr_document_pages == 1
        assert states == [], "page 事件不改状态"

        push(OCR_EVENT_COMPLETE, '{"action":"complete","data":{"pages":2}}')
        App._drain_ocr_events(stub)
        assert stub._ocr_session is None
        assert states[-1][0] == OCR_STATE_IDLE and "2 页" in states[-1][1], states

        stub._ocr_session = {"mode": "document"}
        push(OCR_EVENT_ERROR, '{"action":"error","data":"cancel","code":-21}')
        App._drain_ocr_events(stub)
        assert stub._ocr_session is None
        assert states[-1] == (OCR_STATE_IDLE, "已取消", False), states

        stub._ocr_session = {"mode": "document"}
        push(OCR_EVENT_ERROR, '{"action":"error","data":"cloud","code":-30}')
        App._drain_ocr_events(stub)
        assert states[-1][0] == OCR_STATE_IDLE and states[-1][2] is True
        assert "云端失败" in states[-1][1] and "cloud" in states[-1][1], states

        lines = [line for line, _tag in list(stub._lib_log.queue)]
        assert lines and all("[ocr]" in line for line in lines), lines

        # Worker results (stub render functions): successful render / failure classification / document start and cancel acks.
        renders = {"general": [], "translate": [], "table": []}
        results = []
        stub2 = _types.SimpleNamespace(
            _ocr_ui=_queue.Queue(), _ocr_session={"mode": "general"},
            _ocr_table_payload=None,
            _render_ocr_general=lambda paragraphs: renders["general"].append(paragraphs),
            _render_ocr_translate=lambda pairs: renders["translate"].append(pairs),
            _render_ocr_table=lambda rows: renders["table"].append(rows),
            _ocr_set_state=lambda state=None, text=None, error=False: results.append(
                (state, text, error)),
        )
        stub2._queue_lib_log = lambda source, text: None
        stub2._ocr_result = lambda msg: App._ocr_result(stub2, msg)
        stub2._ocr_document_started = lambda msg: App._ocr_document_started(stub2, msg)
        stub2._ocr_cancel_done = lambda msg: App._ocr_cancel_done(stub2, msg)
        stub2._ocr_ui.put({"op": "result", "mode": "general", "code": 0,
                           "payload": {"paragraphs": [{"text": "甲"}, {"text": "乙"}]}})
        stub2._ocr_ui.put({"op": "result", "mode": "table", "code": 0,
                           "payload": {"cells": [{"text": "A", "table_index": 0}],
                                       "excel_base64": "UEsDBA=="}})
        stub2._ocr_ui.put({"op": "result", "mode": "general", "code": -31,
                           "payload": {}, "last_error": "no device"})
        stub2._ocr_ui.put({"op": "document_started", "rc": -31,
                           "last_error": "no device"})
        App._drain_ocr_ui(stub2)
        assert renders["general"] == [["甲", "乙"]], renders
        assert renders["table"][0] == [("0", "-", "-", "A")], renders
        assert stub2._ocr_table_payload is not None
        assert results[0][0] == OCR_STATE_IDLE and "2 段" in results[0][1], results
        assert results[1][1].startswith("表格识别完成") and "4 字节" in results[1][1]
        assert results[2][2] is True and "设备鉴权上下文缺失" in results[2][1], results
        assert results[3][2] is True and "启动失败" in results[3][1], results

        # On cancel while a document session is running: ack 0 → cancelling (waiting for the async ERROR(-21) to settle).
        stub2._ocr_session = {"mode": "document"}
        stub2._ocr_ui.put({"op": "cancel_done", "rc": 0, "last_error": ""})
        App._drain_ocr_ui(stub2)
        assert results[4][0] == OCR_STATE_CANCELLING, results

        # Late race: when ERROR(-21) arrives first (session already cleared), cancel_done must not produce any new state calls (in particular, must not revert the card out of "cancelling").
        stub2._ocr_session = None
        stub2._ocr_ui.put({"op": "cancel_done", "rc": 0, "last_error": ""})
        App._drain_ocr_ui(stub2)
        assert len(results) == 5, results  # Call with no new state
    print("[ok] OCR 事件泵/结果落地（page/complete/error/失败分类/启动与取消回执）")


def test_ocr_selftest_gates():
    """OCR self-test pure functions: all gates pass / failures in each path / argument validation / error-code classification / Excel write validation."""
    import selftest_ocr_flow as selftest

    from constants import OCR_TABLE_EXPORT_GLOB

    def stats(**overrides):
        base = {
            "general_rc": 0, "general_text": "你好\n世界",
            "translate_rc": 0, "translate_items": 1,
            "table_rc": 0, "table_cells": 2, "table_excel_bytes": 0,
            "table_export_path": None, "table_export_error": None,
            "document_start_rc": 0, "document_pages": 1, "document_items": 3,
            "document_error": "", "cleanup_errors": [],
        }
        base.update(overrides)
        return base

    def gate(gates, keyword):
        return next(item for item in gates if keyword in item[0])

    with tempfile.TemporaryDirectory() as tmp:
        out_dir = pathlib.Path(tmp)
        png = out_dir / "sample.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 8)

        # excel_base64 write validation: bytes match; evidence file naming does not match the Demo trim glob.
        path, size, error = selftest.write_table_export("UEsDBA==", out_dir)
        assert error is None and path is not None and size == 4
        assert path.read_bytes() == b"PK\x03\x04"
        assert path.name.startswith("ocr_selftest_") and path.suffix == ".xlsx"
        assert not pathlib.Path(path.name).match(OCR_TABLE_EXPORT_GLOB)

        # Empty input: nothing is written to disk; invalid base64: error is non-empty (the gate fails based on this).
        assert selftest.write_table_export("", out_dir) == (None, 0, None)
        bad_path, bad_size, bad_error = selftest.write_table_export(
            "not-base64!", out_dir)
        assert bad_path is None and bad_size == 0 and bad_error

        ok_stats = stats()
        gates = selftest.ocr_gates(ok_stats)
        assert len(gates) == 5, gates
        assert all(passed for _, passed, _ in gates), gates

        assert gate(selftest.ocr_gates(stats(general_rc=-31)), "general")[1] is False
        assert gate(selftest.ocr_gates(stats(general_text="   ")),
                    "general")[1] is False
        assert gate(selftest.ocr_gates(stats(translate_items=0)),
                    "translate")[1] is False
        assert gate(selftest.ocr_gates(stats(translate_rc=-30, translate_items=0)),
                    "translate")[1] is False
        assert gate(selftest.ocr_gates(stats(table_rc=-29)), "table")[1] is False
        assert gate(selftest.ocr_gates(stats(table_cells=0, table_excel_bytes=0)),
                    "table")[1] is False
        # Excel write validation fails (missing file / write error): the table gate fails.
        assert gate(selftest.ocr_gates(stats(
            table_excel_bytes=4, table_export_path=str(out_dir / "missing.xlsx"),
            table_export_error=None)), "table")[1] is False
        assert gate(selftest.ocr_gates(stats(
            table_excel_bytes=4, table_export_path=str(path),
            table_export_error="disk full")), "table")[1] is False
        # cells non-empty and no Excel: gate passes (write validation not applicable).
        assert gate(selftest.ocr_gates(stats(table_cells=1)), "table")[1] is True
        assert gate(selftest.ocr_gates(stats(document_pages=0)), "document")[1] is False
        assert gate(selftest.ocr_gates(stats(
            document_start_rc=-31, document_pages=0)), "document")[1] is False
        assert gate(selftest.ocr_gates(stats(cleanup_errors=["x"])),
                    "清理")[1] is False

        # Valid arguments pass; mutually exclusive / nonexistent / suffix / platform / timeout are rejected (exit 1 is handled by main).
        assert selftest.validate_args(
            selftest.parse_args(["--image", str(png)])) is None
        assert selftest.validate_args(
            selftest.parse_args(["--from-screen"]), platform="darwin") is None
        assert selftest.validate_args(selftest.parse_args([])) is not None
        assert selftest.validate_args(
            selftest.parse_args(["--image", str(png), "--from-screen"])) is not None
        assert selftest.validate_args(
            selftest.parse_args(["--from-screen"]), platform="linux") is not None
        assert selftest.validate_args(
            selftest.parse_args(["--image", str(out_dir / "nope.png")])) is not None
        assert selftest.validate_args(
            selftest.parse_args(["--image", __file__])) is not None
        assert selftest.validate_args(
            selftest.parse_args(["--image", str(png), "--document-timeout", "0"])
        ) is not None

        text = selftest.evidence_text(ok_stats, gates)
        assert "[PASS] general" in text, text

    # Error-code classification (aligned with the meeting self-test style).
    assert "DEVICE" in selftest.classify(-31)
    assert "NETWORK" in selftest.classify(-30)
    assert "PARAM" in selftest.classify(-13)
    assert "NOT_STARTED" in selftest.classify(-21)
    assert selftest.classify(-7) == "rc=-7"
    print("[ok] OCR 自测门禁/参数校验/错误码分类/Excel 写盘校验")


def test_clipboard_pure_functions():
    """Clipboard page pure functions: delivery JSON assembly / button state / status-line text (no Tk)."""
    from app import (
        CLIPBOARD_STATE_DELIVERING,
        CLIPBOARD_STATE_IDLE,
        clipboard_backup_status_text,
        clipboard_button_states,
        clipboard_deliver_countdown_text,
        clipboard_deliver_payload,
        clipboard_deliver_result_text,
        clipboard_result_text,
    )
    from constants import CLIPBOARD_MODES, CLIPBOARD_POST_ACTIONS

    assert [v for _, v in CLIPBOARD_MODES] == ["clipboard", "unicode"]
    assert [v for _, v in CLIPBOARD_POST_ACTIONS] == ["none", "enter", "ctrl_enter"]
    assert clipboard_deliver_payload("clipboard", "enter") == {
        "mode": "clipboard", "post_action": "enter"}
    assert clipboard_deliver_payload("unicode", "none") == {
        "mode": "unicode", "post_action": "none"}

    idle = clipboard_button_states(CLIPBOARD_STATE_IDLE, False)
    assert idle == {"read": "normal", "write": "disabled", "backup": "normal",
                    "restore": "normal", "write_png": "normal",
                    "deliver": "disabled"}, idle
    typed = clipboard_button_states(CLIPBOARD_STATE_IDLE, True)
    assert typed["write"] == typed["deliver"] == "normal"
    # Delivery button follows the delivery input box: still usable when the main text box is empty but the delivery box has text.
    deliver_only = clipboard_button_states(CLIPBOARD_STATE_IDLE, False,
                                           has_deliver_text=True)
    assert deliver_only["write"] == "disabled"
    assert deliver_only["deliver"] == "normal"
    busy = clipboard_button_states(CLIPBOARD_STATE_DELIVERING, True)
    assert all(state == "disabled" for state in busy.values()), busy

    assert clipboard_backup_status_text(True) == "备份: 有（可还原）"
    assert clipboard_backup_status_text(False) == "备份: 无"
    countdown = clipboard_deliver_countdown_text(3, "clipboard", "none")
    assert "3 秒后投递" in countdown and "前台应用" in countdown
    assert "changeCount=7" in clipboard_result_text("读取", 0, change_count=7)
    assert "-26" in clipboard_result_text("写入", -26, "stub")
    assert "-30" in clipboard_result_text("写入", -30, "boom")
    assert "辅助功能" in clipboard_deliver_result_text(-30, "boom")
    assert "静默丢弃" in clipboard_deliver_result_text(0)
    assert "rc=7" in clipboard_deliver_result_text(7, "x")
    print("[ok] 剪贴板纯函数（投递 JSON/按钮状态/状态文案）")


def test_selection_pure_functions():
    """Selection page pure functions: event lines / permission text / button state machine / word-retrieval result (no Tk)."""
    from app import (
        selection_button_states,
        selection_event_line,
        selection_monitor_error_text,
        selection_payload_text,
        selection_permission_text,
    )

    idle = selection_button_states(False, False)
    assert idle == {"refresh": "normal", "start": "normal", "stop": "disabled",
                    "get": "normal", "translate": "normal"}, idle
    monitoring = selection_button_states(True, False)
    assert monitoring["start"] == "disabled" and monitoring["stop"] == "normal"
    pending = selection_button_states(True, True)
    assert all(state == "disabled" for state in pending.values()), pending

    line = selection_event_line({"bundle_id": "com.apple.Safari", "method": 1,
                                 "text": "划词文本"}, ts=1700000000.0)
    assert line.startswith("[") and "bundle=com.apple.Safari" in line
    assert "method=1" in line and "划词文本" in line
    # Equivalent fields across both Windows ends: UIA method=11 / clipboard chain 99, Shift+click detect_type=3.
    win_line = selection_event_line({"bundle_id": "notepad.exe", "method": 11,
                                     "detect_type": 3, "pos_level": 1,
                                     "text": "Shift 划词"}, ts=1700000000.0)
    assert "bundle=notepad.exe" in win_line and "method=11" in win_line
    assert "Shift 划词" in win_line
    assert "method=99" in selection_event_line(
        {"method": 99, "text": "剪贴板链"}, ts=1700000000.0)
    long_line = selection_event_line({"text": "x" * 200}, ts=1700000000.0)
    assert "x" * 80 + "…" in long_line, long_line
    assert "bundle=—" in selection_event_line({}, ts=1700000000.0)

    perms = selection_permission_text({"accessibility": True,
                                       "input_monitoring": False})
    assert "辅助功能: 已授权" in perms and "输入监控: 未授权" in perms
    assert "重启" in perms
    assert "重启" in selection_permission_text(None)
    assert "-33" in selection_monitor_error_text(-33)
    assert "重启" in selection_monitor_error_text(-33)
    assert "忙" in selection_monitor_error_text(-28)
    assert "rc=7" in selection_monitor_error_text(7)

    assert selection_payload_text({"text": ""}) == "未检测到选中文本"
    assert selection_payload_text(None) == "未检测到选中文本"
    payload = {"text": "选中文本", "editable": 1, "bundle_id": "com.test",
               "detect_type": 0, "method": 0,
               "bounds": {"start_top_x": 1, "start_top_y": 2,
                          "end_bottom_x": 3, "end_bottom_y": 4}}
    text = selection_payload_text(payload)
    assert "选中文本" in text and "可编辑" in text and "com.test" in text
    assert "(1,2) → (3,4)" in text
    print("[ok] 划词纯函数（事件行/权限文案/状态机/取词结果）")


def test_meeting_audio_source_helpers():
    """Meeting audio source pure functions: label parsing falls back to mic + capture-failure guidance mapping."""
    from app import meeting_capture_guidance, meeting_source_value
    from constants import MEETING_AUDIO_SOURCES

    assert [v for _, v in MEETING_AUDIO_SOURCES] == ["mic", "loopback", "mix"]
    assert meeting_source_value("设备麦克风") == "mic"
    assert meeting_source_value("系统声音") == "loopback"
    assert meeting_source_value("混音") == "mix"
    assert meeting_source_value("loopback") == "loopback"
    assert meeting_source_value("未知") == "mic"
    assert meeting_source_value(None) == "mic"
    # -33 guidance is split by capture source: loopback mentions only screen recording, mic only microphone, mix both.
    loopback_guide = meeting_capture_guidance(-33, "loopback")
    assert "屏幕录制" in loopback_guide and "麦克风" not in loopback_guide
    mic_guide = meeting_capture_guidance(-33, "mic")
    assert "麦克风" in mic_guide and "屏幕录制" not in mic_guide
    mix_guide = meeting_capture_guidance(-33, "mix")
    assert "屏幕录制" in mix_guide and "麦克风" in mix_guide
    assert "屏幕录制" in meeting_capture_guidance(-33)
    assert "13+" in meeting_capture_guidance(-26)
    assert "占用" in meeting_capture_guidance(-28)
    assert "rc=7" in meeting_capture_guidance(7)
    print("[ok] 会议音频源解析与失败引导映射")


def test_meeting_capture_source_wiring():
    """System capture seam: source dispatch / audio callback guard / event callback / release stop+destroy (no Tk)."""
    import threading
    import types as _types

    import ctypes as _c

    from app import App

    class _Cap:
        def __init__(self, start_rc=0):
            self.calls = []
            self.start_rc = start_rc
            self.audio_cb = None
            self.event_cb = None
            self.error = "cap mock"

        def create(self, audio_cb, event_cb=None):
            self.calls.append("create")
            self.audio_cb = audio_cb
            self.event_cb = event_cb
            return _types.SimpleNamespace(value=9)

        def start(self, handle, source):
            self.calls.append(("start", source))
            if self.start_rc != 0:
                self.error = f"screen capture permission denied rc={self.start_rc}"
            return self.start_rc

        def stop(self, handle):
            self.calls.append("stop")
            if self.start_rc != 0:
                # Simulated library-side stop(-21) overwrites last_error: the message must use the value cached at start time.
                self.error = "not started"
            return 0

        def destroy(self, handle):
            self.calls.append("destroy")
            return 0

        def last_error(self):
            return self.error

    class _Dm:
        def start_record(self, handle, addr):
            raise AssertionError("系统音频源不得走 dm.start_record")

    class _Voice:
        def __init__(self):
            self.frames = []

        def put_audio(self, kind, handle, raw):
            self.frames.append((kind, raw))
            return 0

    logs = []
    cap = _Cap()
    voice = _Voice()
    stub = _types.SimpleNamespace(
        _meeting_closed=False, capture=cap, dm=_Dm(), handle=1,
        _meeting_capture=None, _meeting_capture_last_error="",
        _voice_io_lock=threading.Lock(), _meeting_session=None, voice=voice,
    )
    stub._queue_lib_log = lambda source, text: logs.append((source, text))
    stub._meeting_release_capture = lambda: App._meeting_release_capture(stub)
    stub._meeting_start_system_capture = (
        lambda source: App._meeting_start_system_capture(stub, source))
    stub._meeting_stop_capture = lambda addr: App._meeting_stop_capture(stub, addr)
    stub._on_capture_audio = (
        lambda data, size, user: App._on_capture_audio(stub, data, size, user))
    stub._on_capture_event = (
        lambda raw, user: App._on_capture_event(stub, raw, user))

    assert App._meeting_start_capture(stub, "dev-1", "loopback") == 0
    assert cap.calls == ["create", ("start", {"source": "loopback"})], cap.calls
    assert stub._meeting_capture is not None

    # Audio callback guard: dropped when the session is not ready; written directly when normal; finishing counts late_dropped;
    # dropped after the window closes.
    buf = (_c.c_uint8 * 4).from_buffer_copy(b"\x01\x02\x03\x04")
    cap.audio_cb(buf, 4, None)
    assert voice.frames == [], "会话未就绪必须丢弃"
    meeting = {"handle": 7, "addr": "dev-1", "finishing": False}
    stub._meeting_session = meeting
    cap.audio_cb(buf, 4, None)
    assert voice.frames == [("rtasr", b"\x01\x02\x03\x04")], voice.frames
    meeting["finishing"] = True
    cap.audio_cb(buf, 4, None)
    assert len(voice.frames) == 1 and meeting["late_dropped"] == 1, meeting
    stub._meeting_closed = True
    meeting["finishing"] = False
    cap.audio_cb(buf, 4, None)
    assert len(voice.frames) == 1, "关窗后回调必须丢弃"

    # Event callback: error goes to rtasr_err; started goes to rtasr_api.
    cap.event_cb(b'{"action":"capture","event":"error","code":-33}', None)
    cap.event_cb(b'{"action":"capture","event":"started","source":"loopback"}', None)
    assert any(source == "rtasr_err" and "error" in text for source, text in logs)
    assert any(source == "rtasr_api" and "started" in text for source, text in logs)

    # Release: stop + destroy and clear the handle; repeated calls are idempotent.
    App._meeting_release_capture(stub)
    assert cap.calls[-2:] == ["stop", "destroy"] and stub._meeting_capture is None
    App._meeting_release_capture(stub)
    assert cap.calls.count("destroy") == 1

    # start fails (-33): cache the library-side error first, then release; the error message uses the cache (not overwritten by stop).
    stub._meeting_closed = False
    bad = _Cap(start_rc=-33)
    stub.capture = bad
    assert App._meeting_start_system_capture(stub, "mix") == -33
    assert bad.calls == ["create", ("start", {"source": "mix"}), "stop",
                         "destroy"], bad.calls
    assert stub._meeting_capture is None
    assert stub._meeting_capture_last_error == "screen capture permission denied rc=-33"
    detail = App._meeting_capture_error_text(stub, -33, "mix")
    assert "permission denied" in detail and "not started" not in detail, detail
    assert "屏幕录制" in detail and "麦克风" in detail, detail

    # _meeting_stop_capture routing: with a handle, go through capture; without a handle, stop recording via dm.
    stub.capture = cap
    stub._meeting_capture = _types.SimpleNamespace(value=3)
    cap.calls.clear()
    App._meeting_stop_capture(stub, "dev-1")
    assert cap.calls == ["stop", "destroy"] and stub._meeting_capture is None
    stopped = []
    stub._voice_stop_record_quiet = lambda addr: stopped.append(addr)
    App._meeting_stop_capture(stub, "dev-1")
    assert stopped == ["dev-1"]
    print("[ok] 会议系统采集接缝（源分派/回调守卫/事件/释放/路由）")


def test_selection_worker_pipeline():
    """Selection worker: listens for create/start, stop+destroy, get_text, translate (no Tk)."""
    import queue as _queue
    import threading
    import types as _types

    from app import App

    class _Sel:
        def __init__(self, start_rc=0):
            self.calls = []
            self.start_rc = start_rc
            self.event_cb = None

        def monitor_create(self, cb, user=None):
            self.calls.append("create")
            self.event_cb = cb
            return _types.SimpleNamespace(value=5)

        def monitor_start(self, handle):
            self.calls.append("start")
            return self.start_rc

        def monitor_stop(self, handle):
            self.calls.append("stop")
            return 0

        def monitor_destroy(self, handle):
            self.calls.append("destroy")
            return 0

        def get_text(self):
            self.calls.append("get_text")
            return {"text": "选中文本", "bundle_id": "com.test", "editable": 1,
                    "detect_type": 0, "method": 0, "bounds": {}}

        def last_error(self):
            return "sel mock"

    class _Translator:
        def __init__(self):
            self.calls = []

        def translate_mt(self, text, t_from, t_to):
            self.calls.append((text, t_from, t_to))
            return 0, {"dst": [{"translate_text": "译文"}]}

    def _stub(sel, translator):
        stub = _types.SimpleNamespace(
            sel=sel, translator=translator,
            _selection_cmds=_queue.Queue(), _selection_ui=_queue.Queue(),
            _on_selection_event=lambda *args: None, _selection_handle=None,
        )
        thread = threading.Thread(target=App._selection_worker, args=(stub,),
                                  daemon=True)
        thread.start()
        return stub

    sel = _Sel()
    stub = _stub(sel, _Translator())
    stub._selection_cmds.put({"op": "monitor_start"})
    assert stub._selection_ui.get(timeout=5) == {"op": "monitor_started"}
    assert sel.calls[:2] == ["create", "start"], sel.calls
    assert stub._selection_handle is not None
    stub._selection_cmds.put({"op": "get_text"})
    message = stub._selection_ui.get(timeout=5)
    assert message["op"] == "detected", message
    assert message["payload"]["text"] == "选中文本", message
    stub._selection_cmds.put({"op": "monitor_stop"})
    message = stub._selection_ui.get(timeout=5)
    assert message["op"] == "monitor_stopped"
    assert message["rcs"] == {"stop": 0, "destroy": 0}, message
    assert sel.calls[-2:] == ["stop", "destroy"], sel.calls
    stub._selection_cmds.put(None)

    # start -33: destroy cleanup + monitor_failed ack.
    bad = _Sel(start_rc=-33)
    stub = _stub(bad, _Translator())
    stub._selection_cmds.put({"op": "monitor_start"})
    message = stub._selection_ui.get(timeout=5)
    assert bad.calls == ["create", "start", "destroy"], bad.calls
    assert message["op"] == "monitor_failed" and message["rc"] == -33, message
    stub._selection_cmds.put(None)

    # translate: translate cached text directly; for empty text, the worker retrieves the word first, then translates.
    translator = _Translator()
    sel2 = _Sel()
    stub = _stub(sel2, translator)
    stub._selection_cmds.put({"op": "translate", "text": "你好"})
    first = stub._selection_ui.get(timeout=5)
    assert first["op"] == "translated" and first["code"] == 0, first
    stub._selection_cmds.put({"op": "translate", "text": None})
    second = stub._selection_ui.get(timeout=5)
    third = stub._selection_ui.get(timeout=5)
    assert second["op"] == "payload" and second["payload"]["text"] == "选中文本"
    assert third["op"] == "translated", third
    assert translator.calls == [("你好", "auto", "cn"),
                                ("选中文本", "auto", "cn")], translator.calls
    assert sel2.calls.count("get_text") == 1, sel2.calls
    stub._selection_cmds.put(None)
    print("[ok] 划词 worker（监听生命周期/取词/翻译复用取词）")


def test_selection_ui_pending_semantics():
    """Selection UI result handling: only terminate messages clear `_selection_pending`; payload does not clear it."""
    import types as _types

    from app import App

    class _Var:
        def __init__(self):
            self.value = ""

        def set(self, value):
            self.value = value

    states = []
    rendered = []
    stub = _types.SimpleNamespace(
        _selection_pending=True, _selection_monitoring=False,
        _selection_text="", selection_translate_var=_Var())
    stub._selection_set_status = (
        lambda text=None, error=False: states.append((text, error)))
    stub._selection_render_result = lambda text: rendered.append(text)
    stub._selection_load_permissions = lambda: None

    # Intermediate payload from word retrieval before translation: renders the result but does not clear pending and does not set the terminal state.
    App._handle_selection_ui(stub, {"op": "payload", "payload": {"text": "中途"}})
    assert stub._selection_pending is True
    assert stub._selection_text == "中途" and "中途" in rendered[-1], rendered

    # translate terminal state: clears pending.
    App._handle_selection_ui(stub, {
        "op": "translated", "code": 0,
        "payload": {"dst": [{"translate_text": "译文"}]}, "text": "中途"})
    assert stub._selection_pending is False

    # detected (get_text terminal state) and monitor_started also clear pending.
    stub._selection_pending = True
    App._handle_selection_ui(stub, {"op": "detected", "payload": {"text": "取词"}})
    assert stub._selection_pending is False
    stub._selection_pending = True
    App._handle_selection_ui(stub, {"op": "monitor_started"})
    assert stub._selection_pending is False and stub._selection_monitoring is True
    print("[ok] 划词 UI pending（terminate 清位/payload 不清）")


def test_capture_selftest_pure_functions():
    """Capture self-test pure functions: WAV name / energy and fallback decision / permission guidance / gate."""
    import re as _re

    import selftest_capture_flow as selftest

    name = selftest.capture_wav_name("loopback", 1_700_000_000.123)
    assert _re.fullmatch(
        r"capture_selftest_\d{8}_\d{6}_123_loopback\.wav", name), name

    assert selftest.capture_energy_ok("mic", 0, 0) is True
    assert selftest.capture_energy_ok(
        "mix", selftest.LOOPBACK_WINDOW_RMS_THRESHOLD + 1,
        selftest.LOOPBACK_PEAK_THRESHOLD + 1) is True
    assert selftest.capture_energy_ok(
        "loopback", selftest.LOOPBACK_WINDOW_RMS_THRESHOLD,
        selftest.LOOPBACK_PEAK_THRESHOLD + 1) is False
    assert selftest.capture_energy_ok(
        "loopback", selftest.LOOPBACK_WINDOW_RMS_THRESHOLD + 1,
        selftest.LOOPBACK_PEAK_THRESHOLD) is False

    assert selftest.capture_fallback_allowed("mic", -30, True) is True
    assert selftest.capture_fallback_allowed("mic", -30, False) is False
    assert selftest.capture_fallback_allowed("loopback", -30, True) is False
    assert selftest.capture_fallback_allowed("mic", -33, True) is False

    assert "屏幕录制" in selftest.capture_permission_guidance("loopback")
    assert "麦克风" in selftest.capture_permission_guidance("mic")
    assert "屏幕录制" in selftest.capture_permission_guidance("mix")

    def stats(**overrides):
        base = {"source": "loopback", "seconds": 10.0, "start_rc": 0,
                "frames": 500, "bytes": 320000, "rms": 500,
                "window_rms_max": 900, "peak": 5000, "wav_path": None,
                "wav_error": None, "cleanup_errors": [], "fallback": False}
        base.update(overrides)
        return base

    def gate(gates, keyword):
        return next(item for item in gates if keyword in item[0])

    with tempfile.TemporaryDirectory() as tmp:
        out_dir = pathlib.Path(tmp)
        complete = stats()
        selftest.finalize_frames(
            [b"\x00\x00" * 320] * 500, "loopback", out_dir, complete)
        assert complete["frames"] == 500 and complete["peak"] == 0
        assert pathlib.Path(complete["wav_path"]).is_file()
        gates = selftest.capture_gates(complete)
        assert len(gates) == 5, gates
        assert gate(gates, "start")[1] is True
        assert gate(gates, "帧数")[1] is True
        assert gate(gates, "WAV")[1] is True
        assert gate(gates, "能量")[1] is False, "全零 PCM 能量门禁必须失败"

    assert gate(selftest.capture_gates(stats(frames=100)), "帧数")[1] is False
    assert gate(selftest.capture_gates(stats(start_rc=-33)), "start")[1] is False
    assert "权限" in gate(selftest.capture_gates(stats(start_rc=-33)), "start")[2]
    assert gate(selftest.capture_gates(
        stats(start_rc=-30, fallback=True)), "start")[1] is True
    assert gate(selftest.capture_gates(
        stats(cleanup_errors=["x"])), "清理")[1] is False
    # Non-zero cleanup rc (stop -21 / destroy -13) also counts as failure; a default of None is not misjudged.
    assert gate(selftest.capture_gates(stats(stop_rc=-21)), "清理")[1] is False
    assert gate(selftest.capture_gates(stats(destroy_rc=-13)), "清理")[1] is False
    assert gate(selftest.capture_gates(stats(stop_rc=0, destroy_rc=0)), "清理")[1] is True
    # mic energy gate always passes (display only); loopback energy gate is enforced.
    mic_stats = stats(source="mic", rms=0, window_rms_max=0, peak=0)
    assert gate(selftest.capture_gates(mic_stats), "mic")[1] is True
    assert "mic" in gate(selftest.capture_gates(mic_stats), "mic")[0]

    assert selftest.validate_args(selftest.parse_args(["--source", "mix"])) is None
    assert selftest.validate_args(selftest.parse_args(["--source", "xx"])) is not None
    assert selftest.validate_args(selftest.parse_args(["--seconds", "0"])) is not None
    assert selftest.validate_args(
        selftest.parse_args(["--expect-tone-hz", "440"])) is None
    assert selftest.validate_args(
        selftest.parse_args(["--expect-tone-hz", "0"])) is not None

    import math
    import wave
    from array import array

    def tone_pcm(hz, seconds=1.0):
        rate = selftest.PCM_SAMPLE_RATE
        samples = array("h", (
            int(12000 * math.sin(2.0 * math.pi * hz * index / rate))
            for index in range(int(seconds * rate))
        ))
        return samples.tobytes()

    # Both 440Hz and the ~479Hz resulting from the 44.1kHz endpoint being resampled at 48kHz must be detected.
    assert abs(selftest.tone_frequency_hz(tone_pcm(440)) - 440) <= 1
    assert abs(selftest.tone_frequency_hz(tone_pcm(479)) - 479) <= 1
    with tempfile.TemporaryDirectory() as tmp:
        probe = pathlib.Path(tmp) / "probe.wav"
        selftest.write_tone_wav(probe, 440.0, seconds=1.0,
                                sample_rate=selftest.PCM_SAMPLE_RATE)
        with wave.open(str(probe), "rb") as wav:
            raw = wav.readframes(wav.getnframes())
        assert abs(selftest.tone_frequency_hz(raw) - 440) <= 1

    assert gate(selftest.capture_gates(
        stats(expect_tone_hz=440.0, tone_hz=440.0)), "主频")[1] is True
    assert gate(selftest.capture_gates(
        stats(expect_tone_hz=440.0, tone_hz=479.0)), "主频")[1] is False
    assert gate(selftest.capture_gates(
        stats(expect_tone_hz=440.0, tone_hz=None)), "主频")[1] is False
    assert not any("主频" in item[0] for item in selftest.capture_gates(stats()))
    assert "PERMISSION" in selftest.classify(-33)
    assert "BUSY" in selftest.classify(-28)
    assert selftest.classify(-7) == "rc=-7"
    print("[ok] 采集自测纯函数（WAV 名/能量回退判定/权限引导/主频门禁）")


def test_transfer_pure_functions():
    """Quick transfer page pure functions: channel default directories (channel × platform), status/file-line text, button state machine."""
    import unittest.mock as _mock

    from app import effective_channel_id, transfer_default_download_dir
    from constants import (
        TRANSFER_STATE_CANCELLING,
        TRANSFER_STATE_IDLE,
        TRANSFER_STATE_RUNNING,
        transfer_button_states,
        transfer_channel_app_dir,
        transfer_default_dir,
        transfer_event_line,
        transfer_home_root,
        transfer_status_text,
    )

    channels = {
        "default_channel": "mspeech",
        "channels": {
            "mspeech": {"app_dir_name": ".Assistant5"},
            "showcome": {"app_dir_name": ".SHOWCOME"},
        },
    }
    assert transfer_channel_app_dir(channels, "mspeech") == ".Assistant5"
    assert transfer_channel_app_dir(channels, "showcome") == ".SHOWCOME"
    # Unknown channel falls back to default_channel; missing config / blank field falls back to .Assistant5.
    assert transfer_channel_app_dir(channels, "nope") == ".Assistant5"
    assert transfer_channel_app_dir(None, "mspeech") == ".Assistant5"
    assert transfer_channel_app_dir({"channels": {"x": {"app_dir_name": "  "}}}, "x") == \
        ".Assistant5"

    assert transfer_default_dir(".Assistant5", "/Users/u") == \
        "/Users/u/.Assistant5/OfflineRecordFiles"
    assert transfer_default_dir(".SHOWCOME", "/Users/u") == \
        "/Users/u/.SHOWCOME/OfflineRecordFiles"
    assert transfer_default_dir(
        ".Assistant5", "C:\\Users\\u\\AppData\\Roaming", True) == \
        "C:\\Users\\u\\AppData\\Roaming\\.Assistant5\\OfflineRecordFiles"
    assert transfer_home_root({"HOME": "/Users/u"}) == "/Users/u"
    assert transfer_home_root({"HOME": "  "}) is None
    assert transfer_home_root({"APPDATA": "C:\\AppData"}, True) == "C:\\AppData"
    assert transfer_home_root({}, True) is None

    # Valid channel: MSPEECH_CHANNEL must exist in the config; the displayed default directory follows the channel
    # (home root depends on the running platform: Windows `%APPDATA%`, otherwise `$HOME`).
    if sys.platform.startswith("win"):
        env_default = {"APPDATA": "C:\\Users\\u\\AppData\\Roaming"}
        expected_showcome = "C:\\Users\\u\\AppData\\Roaming\\.SHOWCOME\\OfflineRecordFiles"
        expected_mspeech = "C:\\Users\\u\\AppData\\Roaming\\.Assistant5\\OfflineRecordFiles"
    else:
        env_default = {"HOME": "/Users/u"}
        expected_showcome = "/Users/u/.SHOWCOME/OfflineRecordFiles"
        expected_mspeech = "/Users/u/.Assistant5/OfflineRecordFiles"
    with _mock.patch.dict(os.environ, {"MSPEECH_CHANNEL": "showcome"}):
        assert effective_channel_id(channels) == "showcome"
        assert transfer_default_download_dir(
            channels, env=env_default) == expected_showcome
    with _mock.patch.dict(os.environ, {"MSPEECH_CHANNEL": "ghost"}):
        assert effective_channel_id(channels) == "mspeech"
        assert transfer_default_download_dir(
            channels, env=env_default) == expected_mspeech

    # When the runtime env is unset, derive it from the artifact's build_channel (compile time); env takes precedence over build_channel.
    with _mock.patch.dict(os.environ, {"MSPEECH_CHANNEL": ""}):
        assert effective_channel_id(
            channels, {"build_channel": "showcome"}) == "showcome"
        assert transfer_default_download_dir(
            channels, env=env_default,
            build_info={"build_channel": "showcome"}) == expected_showcome
        with _mock.patch.dict(os.environ, {"MSPEECH_CHANNEL": "mspeech"}):
            assert effective_channel_id(
                channels, {"build_channel": "showcome"}) == "mspeech"

    # Status line: state/error (-33 permission guidance)/completed/cancelled.
    assert transfer_status_text({
        "event": "state", "status": "ftp_enabling", "progress": 10,
        "message": ""}) == "正在开启设备热点…（10%）"
    assert transfer_status_text({
        "event": "state", "status": "syncing", "progress": 60,
        "message": "正在比对增量…"}) == "正在比对增量…（60%）"
    assert transfer_status_text({"event": "state", "status": "weird"}) == "weird"
    assert transfer_status_text({
        "event": "state", "status": "done", "progress": 100,
        "message": "传输结束"}) == "传输结束（100%）"
    err33 = transfer_status_text({
        "event": "error", "code": -33, "detail": "WIFI_CONNECT_FAILED: x"})
    # -33 guidance covers four items: WiFi/hotspot/location/network segment; screen-recording/microphone permission wording must not appear (M1).
    assert "rc=-33" in err33 and "管理员" in err33 and "定位服务" in err33
    assert "192.168.0" in err33
    assert "屏幕录制" not in err33 and "麦克风" not in err33
    err30 = transfer_status_text({
        "event": "error", "code": -30, "detail": "FTP_LIST_FAILED: 550"})
    assert "rc=-30" in err30 and "管理员" not in err30
    assert transfer_status_text({
        "event": "completed", "synced": 3, "total": 3, "failed": []}) == "同步完成 3/3"
    assert transfer_status_text({
        "event": "completed", "synced": 1, "total": 3, "failed": ["a", "b"]}) == \
        "同步完成 1/3，2 个失败"
    assert transfer_status_text({
        "event": "cancelled", "synced": 1, "total": 3}) == "已取消（已同步 1/3）"
    assert transfer_status_text({"event": "file"}) == ""
    assert transfer_status_text(None) == ""

    # File result line: ok/fail (on failure, append the first line of the reason).
    assert transfer_event_line({
        "event": "file", "name": "CALL_1.opus", "index": 1, "total": 3,
        "ok": True, "error": ""}) == "[ok] CALL_1.opus (1/3)"
    assert transfer_event_line({
        "event": "file", "name": "CALL_2.opus", "index": 2, "total": 3,
        "ok": False, "error": "TRANSFER_ERROR: x\ny"}) == \
        "[fail] CALL_2.opus (2/3)：TRANSFER_ERROR: x"
    assert transfer_event_line({"event": "state"}) == ""

    # Button state machine: idle allows start/browse, running allows cancel, cancelling disables everything.
    idle = transfer_button_states(TRANSFER_STATE_IDLE)
    assert idle["start"] == "normal" and idle["cancel"] == "disabled"
    assert idle["device"] == "readonly" and idle["mode"] == "readonly"
    running = transfer_button_states(TRANSFER_STATE_RUNNING)
    assert running["start"] == "disabled" and running["cancel"] == "normal"
    assert running["device"] == "disabled" and running["download_browse"] == "disabled"
    cancelling = transfer_button_states(TRANSFER_STATE_CANCELLING)
    assert cancelling["start"] == "disabled" and cancelling["cancel"] == "disabled"
    print("[ok] 快传页纯函数（渠道默认目录/状态文案/文件行/按钮状态机）")


def test_transfer_selftest_pure_functions():
    """Pure functions for the fast-transfer self-test: WAV duration / metadata records / zero increment / parameter validation / error classification / gates."""
    import json as _json
    import wave as _wave

    import selftest_transfer_flow as selftest

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        wav = root / "CALL_x.wav"
        with _wave.open(str(wav), "wb") as fh:
            fh.setnchannels(1)
            fh.setsampwidth(2)
            fh.setframerate(16000)
            fh.writeframes(b"\x00\x00" * 320)
        assert selftest.wav_duration_seconds(wav) == 0.02
        assert selftest.wav_info(wav) == (640, 0.02)

        (root / "metadata.json").write_text(_json.dumps(
            {"devices": {"wired": {"files": {"CALL_x.wav": {"size": 1}}}}}),
            encoding="utf-8")
        assert selftest.metadata_records(root, "wired", "CALL_x.wav")
        assert not selftest.metadata_records(root, "wired", "missing.wav")
        assert not selftest.metadata_records(root / "none", "wired", "CALL_x.wav")

    assert selftest.opus_to_wav_name("CALL_1.opus") == "CALL_1.wav"
    assert selftest.opus_to_wav_name("NOTE_A.OPUS") == "NOTE_A.wav"
    assert selftest.zero_increment({"synced": 2, "total": 2}, [])
    assert selftest.zero_increment({"synced": 2, "total": 2}, [], 2)
    assert not selftest.zero_increment({"synced": 2, "total": 2}, [], 3)
    assert not selftest.zero_increment({"synced": 1, "total": 2}, [])
    assert not selftest.zero_increment(
        {"synced": 2, "total": 2}, [{"event": "file"}])
    assert not selftest.zero_increment(None, [])

    assert selftest.validate_args(selftest.parse_args(["--mode", "wired"])) is None
    assert selftest.validate_args(selftest.parse_args(["--mode", "wifi"])) is not None
    assert selftest.validate_args(
        selftest.parse_args(["--mode", "wifi", "--addr", "4#aa"])) is None
    assert selftest.validate_args(
        selftest.parse_args(["--mode", "wired", "--source", "/no/such/dir"])) is not None
    with tempfile.TemporaryDirectory() as empty_source:
        assert selftest.validate_args(
            selftest.parse_args(
                ["--mode", "wired", "--source", empty_source])) is not None  # Missing RECORDS
    with tempfile.TemporaryDirectory() as source:
        records = pathlib.Path(source) / "RECORDS"
        records.mkdir()
        (records / "CALL.opus").write_bytes(b"x")
        assert selftest.validate_args(
            selftest.parse_args(["--mode", "wired", "--source", source])) is None
    assert selftest.validate_args(
        selftest.parse_args(["--mode", "wired", "--timeout", "0"])) is not None
    assert "PERMISSION" in selftest.classify(-33)
    assert "SYSTEM" in selftest.classify(-30)
    assert selftest.classify(-7) == "rc=-7"

    # Gate negative cases: missing WAV and a second run with file events must fail; empty directory with total==0 passes.
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        source = root / "src"
        records = source / "RECORDS"
        records.mkdir(parents=True)
        (records / "CALL_x.opus").write_bytes(b"x")
        def run(**overrides):
            base = {"start_rc": 0, "terminal": "done", "timeout": False,
                    "completed": {"synced": 1, "total": 1},
                    "file_events": [{"event": "file", "name": "CALL_x.opus",
                                     "index": 1, "total": 1, "ok": True}],
                    "error_events": [], "cleanup_errors": [], "destroy_rc": 0}
            base.update(overrides)
            return base

        stats = {
            "source": str(source), "using_fixture": False,
            "source_opus_count": 1, "download_dir": str(root / "out"),
            "run1": run(),
            "run2": run(),
            "empty": run(completed={"synced": 0, "total": 0}, file_events=[]),
            "missing_records": run(error_events=[{
                "event": "error", "code": -13, "error_code": "INVALID_SOURCE",
                "detail": "INVALID_SOURCE: MD-REC 缺少 RECORDS 目录"}]),
            "cleanup_errors": [],
        }
        gates = selftest.wired_gates(stats)

        def gate(name_keyword):
            return next(item for item in gates if name_keyword in item[0])

        assert gate("WAV")[1] is False, "缺 WAV 时生成门禁必须失败"
        assert gate("零增量")[1] is False, "二次运行有 file 事件必须失败"
        assert gate("空源目录")[1] is True
        assert gate("缺少 RECORDS")[1] is True
        assert gate("metadata")[1] is False
        assert gate("清理")[1] is True, "destroy_rc 全 0 时清理门禁应通过"

        def gate_of(current_stats, name_keyword):
            return next(item for item in selftest.wired_gates(current_stats)
                        if name_keyword in item[0])

        # Cleanup gate: destroy rc nonzero/missing must fail.
        stats["run2"] = run(destroy_rc=-30)
        assert gate_of(stats, "清理")[1] is False
        stats["run2"] = run(destroy_rc=None)
        assert gate_of(stats, "清理")[1] is False

        # Zero-increment gate: run2 total differing from run1 (missed scan) must fail — no file events, to isolate the expected_total branch.
        stats["run1"] = run(completed={"synced": 2, "total": 2})
        stats["run2"] = run(file_events=[], completed={"synced": 2, "total": 1})
        assert gate_of(stats, "零增量")[1] is False
    print("[ok] 快传自测纯函数（WAV/元数据/零增量/参数校验/门禁）")


def main() -> int:
    """Run all test cases after global isolation: zero writes to the real `logs/voice_debug.log` and engine logs."""
    import app as app_module

    tmp = tempfile.TemporaryDirectory()
    tmp_dir = pathlib.Path(tmp.name)
    engine_env = {
        "MSPEECH_VOICE_DEBUG": "0",
        "MSPEECH_VOICE_DEBUG_LOG": str(tmp_dir / "voice_engine_debug.log"),
    }
    inserted_env = {key: value for key, value in engine_env.items() if key not in os.environ}
    os.environ.update(inserted_env)
    patches = [
        unittest.mock.patch.object(app_module, "LOG_DIR", tmp_dir),
        unittest.mock.patch.object(app_module, "LOG_FILE", tmp_dir / "voice_debug.log"),
    ]
    for patcher in patches:
        patcher.start()
    try:
        test_locate_and_abi()
        test_ble_library_detection()
        test_build_info_channel()
        test_build_label_text()
        test_mac_roundtrip()
        test_display_name()
        test_led_payload()
        test_theme_parsing()
        test_reset_binding()
        test_cloud_bindings()
        test_ocr_binding()
        test_desktop_bindings()
        test_clipboard_pure_functions()
        test_selection_pure_functions()
        test_meeting_audio_source_helpers()
        test_meeting_capture_source_wiring()
        test_selection_worker_pipeline()
        test_selection_ui_pending_semantics()
        test_capture_selftest_pure_functions()
        test_transfer_pure_functions()
        test_transfer_selftest_pure_functions()
        test_voice_create_user_passthrough()
        test_voice_language_table()
        test_sdk_artifact_completeness()
        test_tts_button_states()
        test_tts_speaker_filter()
        test_tts_speaker_select_fills_audition_text()
        test_tts_audition_validation()
        test_tts_param_request_fields()
        test_tts_worker_pipeline()
        test_tts_audio_callback_dump_gate()
        test_tts_dump_wav_and_prune()
        test_tts_event_state_machine()
        test_tts_ui_drain_results()
        test_meeting_format_helpers()
        test_meeting_button_states()
        test_meeting_start_guard()
        test_meeting_row_from_event()
        test_meeting_export_content()
        test_meeting_events_drain()
        test_meeting_events_final_only()
        test_meeting_stop_idempotent()
        test_meeting_close_during_pending_start_waits()
        test_meeting_start_capture_rejects_after_closed()
        test_meeting_start_capture_raises_rolls_back()
        test_meeting_export_writes_and_prunes()
        test_meeting_tick_generation_stops_stale_chain()
        test_meeting_worker_pipeline()
        test_meeting_ui_drain_results()
        test_meeting_connection_lost_abort()
        test_meeting_voice_key_mutex()
        test_meeting_selftest_gates()
        test_ocr_mode_helpers()
        test_ocr_result_formatting()
        test_ocr_export_name_and_glob()
        test_ocr_worker_pipeline()
        test_ocr_events_and_results()
        test_ocr_selftest_gates()
        test_event_describe()
        test_unsynced_file_count_orchestration()
        test_authentication_event_unlocks_unsynced_query()
        test_paired_entries()
        test_app_calls_use_wrapped_bindings()
        test_voice_shared_pure_functions()
        test_voice_convergence_gates()
        test_voice_state_partial_init_is_safe()
        test_voice_event_captures_token()
        test_voice_result_translation_trigger()
        test_voice_finish_flow_immediate_stop()
        test_voice_finish_routes_aiui_kind()
        test_voice_finish_prioritized_over_translate()
        test_pcm_written_directly_from_callback()
        test_pcm_stats_update_and_rms()
        test_pcm_energy_text()
        test_pcm_callback_energy_and_dump_accumulate()
        test_voice_start_engine_selection()
        test_voice_start_dump_env_gating()
        test_voice_start_rollback_on_create_error()
        test_voice_start_rollback_on_start_rc()
        test_voice_start_rollback_on_start_error()
        test_voice_start_rollback_aiui_engine()
        test_voice_language_selected_updates_index()
        test_pcm_dump_wav_write_and_single_shot()
        test_pcm_dump_prune_keeps_newest()
        test_pcm_dump_cap_truncation()
        test_pcm_windows_cap_truncation()
        test_snapshot_pcm_stats_locked()
        test_pcm_energy_logged_on_finish()
        test_pcm_energy_logged_on_abort()
        test_abort_end_exception_keeps_session()
        test_lib_log_format_and_trim()
        test_debug_log_append_and_rotate()
        test_clear_source_log_marker()
        test_voice_chain_debug_lines()
        test_voice_error_status_line_routing()
        test_released_final_routes_to_owner()
        test_late_final_unknown_token_dropped()
        test_cleaned_identity_late_final_dropped_closed()
        test_released_final_routes_owner_with_active_other()
        test_voice_append_final_clear_interim_gate()
        test_released_final_clears_own_interim()
        test_released_final_clears_stale_own_interim_with_active_other()
        test_active_final_resets_interim_owner()
        test_overlapping_released_sessions_route_by_token()
        test_pending_translation_routes_after_other_session()
        test_late_empty_final_skips_translation()
        test_mt_pending_does_not_block_new_session()
        test_release_frees_busy_immediately()
        test_late_final_after_release_routes_to_owner()
        test_finished_op_releases_and_clears()
        test_wait_voice_finished_after_release()
        test_manager_lifecycle()
        test_tk_widgets()
        print("ALL OK")
        return 0
    finally:
        for patcher in reversed(patches):
            patcher.stop()
        for key in inserted_env:
            os.environ.pop(key, None)
        tmp.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
