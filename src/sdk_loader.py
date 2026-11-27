# -*- encoding: utf-8 -*-
"""Unified dynamic library loading file.

Responsibilities:
1. Locate the mspeech_sdk artifact directory (containing `<os>_<arch>/`, e.g. `macos_arm64/`);
2. Set the `MSPEECH_SDK_DIR` environment variable — device_manager uses it internally to load the five sibling libraries;
3. Provide full C ABI bindings for device_manager via ctypes plus convenience methods for common composite parameters;
4. Provide bindings for the cloud speech/translation/synthesis/OCR libraries (`VoiceLib`/`TranslatorLib`/`TtsLib`/`OcrLib`),
   and desktop capability library bindings (`ClipboardLib`/`SelectionLib`/`CaptureLib`/`TransferLib`), with ARGTYPES matching
   the official ctypes bindings in `src/mspeech_sdk/` entry by entry (to prevent drift).

Path lookup order (first hit wins):
  1. Environment variable `MSPEECH_SDK_DIR`;
  2. `<repo>/sdk` (artifact source of this repository, containing `<os>_<arch>/` subdirectories);
  3. `<src>/mspeech_sdk` (self-contained directory after packaging);
  4. `<src>/../mspeech_sdk` (sibling packaging layout).
"""
from __future__ import annotations

import contextlib
import ctypes as c
import json
import os
import pathlib
import platform
import struct
import sys

def _arch() -> str:
    """Artifact architecture name: `arm64` / `x86` / `x64`.

    Windows determines 32-bit by pointer width: a 32-bit Python under WOW64 may still get
    `PROCESSOR_ARCHITECTURE=AMD64`, so checking only `platform.machine()` would wrongly select the x64 artifact.
    """
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if sys.platform == "win32" and struct.calcsize("P") * 8 == 32:
        return "x86"
    return "x64"


def _platform() -> tuple[str, str]:
    """`(artifact subdirectory, device_manager file name)`; the subdirectory is `<os>_<arch>`."""
    arch = _arch()
    if sys.platform == "darwin":
        return f"macos_{arch}", "libmspeech_device_manager.dylib"
    if sys.platform.startswith("linux"):
        return f"linux_{arch}", "libmspeech_device_manager.so"
    return f"windows_{arch}", "mspeech_device_manager.dll"


_PLATFORM_SUBDIR, _DEVICE_MANAGER_LIB = _platform()


def _platform_lib(stem: str) -> str:
    """Shared library file name: `mspeech_voice` → `libmspeech_voice.dylib`/`.so`/`mspeech_voice.dll`."""
    if _PLATFORM_SUBDIR.startswith("windows_"):
        return f"{stem}.dll"
    suffix = ".dylib" if _PLATFORM_SUBDIR.startswith("macos_") else ".so"
    return f"lib{stem}{suffix}"


def _cdll(path: str) -> c.CDLL:
    """Load a dynamic library; on Windows use LOAD_WITH_ALTERED_SEARCH_PATH so that dependent DLLs
    (third-party runtimes such as libusb-1.0.dll, distributed in the same directory as the SDK libraries) resolve from the library's own directory."""
    if _PLATFORM_SUBDIR.startswith("windows_"):
        return c.CDLL(path, winmode=8)
    return c.CDLL(path)


_DM_CB = c.CFUNCTYPE(None, c.c_int32, c.POINTER(c.c_uint8), c.c_int32, c.c_char_p, c.c_uint32, c.c_void_p)

P = c.c_void_p
U8P = c.POINTER(c.c_uint8)
I64P = c.POINTER(c.c_int64)


def _key_bytes(key) -> bytes:
    """Session key → C text argument (`c_char_p` accepts only bytes; already-encoded inputs are supported too)."""
    if isinstance(key, (bytes, bytearray)):
        return bytes(key)
    return str(key).encode("utf-8")


class DmConfig(c.Structure):
    _fields_ = [
        ("device_names", c.c_char_p),
        ("paired_only", c.c_int32),
        ("enable_usb", c.c_int32),
        ("enable_ble", c.c_int32),
        ("usb_scan_interval_ms", c.c_uint32),
        ("flags", c.c_uint32),
    ]


# Keep entry-by-entry parity with src/mspeech_sdk/mspeech_device_manager.py (51 exports).
ARGTYPES = {
    "abi_version": [],
    "build_info_json": [c.c_char_p, c.c_uint32],
    "create": [c.POINTER(DmConfig), _DM_CB, P, c.POINTER(c.c_void_p)],
    "start": [P],
    "stop": [P],
    "destroy": [P],
    "connect": [P, c.c_char_p],
    "disconnect": [P, c.c_char_p],
    "device_count": [P],
    "refresh_device_info": [P, c.c_char_p],
    "request_work_mode": [P, c.c_char_p],
    "request_slave_versions": [P, c.c_char_p],
    "slave_ota_command": [P, c.c_char_p, c.c_uint8, U8P, U8P, c.c_uint32],
    "get_device_info_json": [P, c.c_char_p, c.c_char_p, c.c_int32],
    "list_devices_json": [P, c.c_char_p, c.c_int32],
    "get_all_devices_json": [c.c_char_p, c.c_int32],
    "get_custom_key": [P, c.c_char_p, c.c_uint8, c.c_char_p, c.c_int32],
    "last_error": [c.c_char_p, c.c_uint32],
    "get_battery": [P, c.c_char_p, I64P],
    "get_dpi": [P, c.c_char_p, I64P],
    "get_polling_rate": [P, c.c_char_p, I64P],
    "get_work_mode": [P, c.c_char_p, I64P],
    "get_flip_page": [P, c.c_char_p, I64P],
    "get_laser_mode": [P, c.c_char_p, I64P],
    "get_led_intensity": [P, c.c_char_p, I64P],
    "get_touchpad_sensitivity": [P, c.c_char_p, I64P],
    "set_dpi": [P, c.c_char_p, c.c_uint32],
    "set_polling_rate": [P, c.c_char_p, c.c_uint32],
    "set_sleep_time": [P, c.c_char_p, c.c_uint32],
    "set_flip_page": [P, c.c_char_p, c.c_uint32],
    "set_laser_mode": [P, c.c_char_p, c.c_uint32],
    "set_wheel_mode": [P, c.c_char_p, c.c_uint32],
    "set_touchpad_sensitivity": [P, c.c_char_p, c.c_uint32],
    "set_utc_timestamp": [P, c.c_char_p, c.c_uint32],
    "set_led_intensity": [P, c.c_char_p, c.c_uint8, c.c_uint8],
    "set_rgb_backlight_param": [P, c.c_char_p, c.c_uint8, c.c_uint8],
    "set_led_rgb": [P, c.c_char_p, c.c_uint8, c.c_uint32, U8P, c.c_uint32],
    "set_custom_key": [P, c.c_char_p, c.c_uint8, c.c_uint8, c.c_uint8, U8P, c.c_uint32],
    "write_device_mac": [P, c.c_char_p, c.c_char_p],
    "start_record": [P, c.c_char_p],
    "stop_record": [P, c.c_char_p],
    "start_ota": [P, c.c_char_p, c.c_char_p],
    "end_ota": [P, c.c_char_p],
    "start_receiver_ota": [P, c.c_char_p, c.c_char_p],
    "end_receiver_ota": [P, c.c_char_p],
    "scan_dongle_device": [P, c.c_char_p, U8P, c.c_uint32, c.c_uint8],
    "connect_dongle_device": [P, c.c_char_p, U8P],
    "remove_dongle_device": [P, c.c_char_p, U8P],
    "request_connected_devices": [P, c.c_char_p],
    "reset_dongle_device": [P, c.c_char_p],
    "set_ftp_transfer": [P, c.c_char_p, c.c_int32],
    "get_unsynced_file_count": [P, c.c_char_p],
    "get_wifi_credentials": [P, c.c_char_p, c.c_char_p, c.c_int32, c.c_char_p, c.c_int32],
}

VOICE_CB = c.CFUNCTYPE(None, c.c_int32, c.c_char_p, c.c_void_p)
TR_CB = c.CFUNCTYPE(None, c.c_int32, c.c_char_p, c.c_void_p)
TTS_EVENT_CB = c.CFUNCTYPE(None, c.c_int32, c.c_char_p, c.c_void_p)
TTS_AUDIO_CB = c.CFUNCTYPE(None, c.POINTER(c.c_uint8), c.c_int32, c.c_void_p)
OCR_CB = c.CFUNCTYPE(None, c.c_int32, c.c_char_p, c.c_void_p)
# Selection event / raw mouse event / captured audio / capture event / fast transfer event callbacks (same types as the official bindings).
SELECTION_CB = c.CFUNCTYPE(None, c.c_char_p, c.c_void_p)
SELECTION_MOUSE_CB = c.CFUNCTYPE(
    None, c.c_int32, c.c_double, c.c_double, c.c_int32, c.c_int32, c.c_void_p)
CAPTURE_AUDIO_CB = c.CFUNCTYPE(None, c.POINTER(c.c_uint8), c.c_int32, c.c_void_p)
CAPTURE_EVENT_CB = c.CFUNCTYPE(None, c.c_char_p, c.c_void_p)
TRANSFER_EVENT_CB = c.CFUNCTYPE(None, c.c_char_p, c.c_void_p)

# Keep entry-by-entry parity with src/mspeech_sdk/mspeech_voice.py (25 exports, prefix mspeech_voice_).
VOICE_ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "set_app_version": [c.c_char_p],
    "iat_create": [c.c_char_p, VOICE_CB, P, c.POINTER(c.c_void_p)],
    "iat_start": [P],
    "iat_put_audio": [P, c.POINTER(c.c_uint8), c.c_int32],
    "iat_end": [P],
    "iat_stop": [P],
    "iat_destroy": [P],
    "aiui_create": [c.c_char_p, VOICE_CB, P, c.POINTER(c.c_void_p)],
    "aiui_start": [P],
    "aiui_put_audio": [P, c.POINTER(c.c_uint8), c.c_int32],
    "aiui_end": [P],
    "aiui_stop": [P],
    "aiui_destroy": [P],
    "rtasr_create": [c.c_char_p, VOICE_CB, P, c.POINTER(c.c_void_p)],
    "rtasr_start": [P],
    "rtasr_put_audio": [P, c.POINTER(c.c_uint8), c.c_int32],
    "rtasr_end": [P],
    "rtasr_stop": [P],
    "rtasr_destroy": [P],
    "ost_create": [c.c_char_p, VOICE_CB, P, c.POINTER(c.c_void_p)],
    "ost_transcribe": [P, c.c_char_p],
    "ost_cancel": [P],
    "ost_destroy": [P],
}

# Keep entry-by-entry parity with src/mspeech_sdk/mspeech_translator.py (10 exports, prefix mspeech_tr_).
TRANSLATOR_ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "set_app_version": [c.c_char_p],
    "detect": [c.c_char_p, c.c_char_p, c.c_char_p, c.c_int32],
    "translate_mt": [c.c_char_p, c.c_char_p, c.c_char_p, c.c_char_p, c.c_int32],
    "at_create": [TR_CB, P, c.POINTER(c.c_void_p)],
    "at_start": [P, c.c_char_p, c.c_char_p, c.c_char_p],
    "at_set_context_json": [P, c.c_char_p],
    "at_cancel": [P],
    "at_destroy": [P],
}

# Keep entry-by-entry parity with src/mspeech_sdk/mspeech_tts.py (21 exports, ABI2).
TTS_ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "set_app_version": [c.c_char_p],
    "get_speakers_json": [c.c_char_p, c.c_char_p, c.c_int32],
    "create": [c.c_char_p, TTS_EVENT_CB, TTS_AUDIO_CB, P, c.POINTER(c.c_void_p)],
    "start": [P, c.c_char_p],
    "play": [P, c.c_char_p],
    "audition": [P, c.c_int32, c.c_char_p],
    "pause_playback": [],
    "resume_playback": [],
    "stop": [P],
    "destroy": [P],
    "get_output_devices_json": [c.c_char_p, c.c_char_p, c.c_int32],
    "set_output_device": [c.c_char_p],
    "get_playback_state_json": [c.c_char_p, c.c_int32],
    "pcm_stream_open": [P, c.c_char_p, c.POINTER(c.c_uint64)],
    "pcm_stream_write": [P, c.c_uint64, c.c_char_p, c.c_int32, c.c_int32],
    "pause_stream": [P, c.c_uint64],
    "resume_stream": [P, c.c_uint64],
    "stop_stream": [P, c.c_uint64],
    "stop_playback": [],
}

# Keep entry-by-entry parity with src/mspeech_sdk/mspeech_ocr.py (10 exports, prefix mspeech_ocr_).
OCR_ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "set_app_version": [c.c_char_p],
    "general": [c.c_char_p, c.c_char_p, c.c_int32],
    "translate": [c.c_char_p, c.c_char_p, c.c_int32],
    "table": [c.c_char_p, c.c_char_p, c.c_int32],
    "document_create": [OCR_CB, P, c.POINTER(c.c_void_p)],
    "document_start": [P, c.c_char_p],
    "document_cancel": [P],
    "document_destroy": [P],
}

# Keep entry-by-entry parity with src/mspeech_sdk/mspeech_clipboard.py (15 exports, prefix mspeech_clipboard_).
CLIPBOARD_ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "write_text": [c.c_char_p],
    "write_text_verified": [c.c_char_p, c.c_int32],
    "read_text": [c.c_char_p, c.c_int32],
    "write_png": [c.POINTER(c.c_uint8), c.c_int32],
    "write_image_rgba": [c.POINTER(c.c_uint8), c.c_int32, c.c_int32, c.c_int32, c.c_int32],
    "backup": [],
    "restore": [],
    "backup_create": [c.POINTER(c.c_void_p)],
    "restore_backup": [c.c_void_p],
    "backup_destroy": [c.c_void_p],
    "clear": [],
    "change_count": [],
    "deliver_text": [c.c_char_p, c.c_char_p],
}

# Keep entry-by-entry parity with src/mspeech_sdk/mspeech_selection.py (11 exports, prefix mspeech_selection_).
SELECTION_ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "get_text": [c.c_char_p, c.c_int32],
    "is_focused_element_editable": [c.POINTER(c.c_int32)],
    "monitor_create": [SELECTION_CB, P, c.POINTER(c.c_void_p)],
    "monitor_start": [P],
    "monitor_set_mouse_callback": [P, SELECTION_MOUSE_CB, P],
    "monitor_set_mouse_move_enabled": [P, c.c_int32],
    "monitor_stop": [P],
    "monitor_destroy": [P],
    "check_permissions": [c.c_char_p, c.c_int32],
}

# ABI 2 additive extension (AX selection range save/restore, macOS only); skipped when the symbol is missing from older libraries, does not block loading.
SELECTION_OPTIONAL_ARGTYPES = {
    "record_focus_range": [],
    "restore_focus_range": [],
}

# Keep entry-by-entry parity with src/mspeech_sdk/mspeech_capture.py (8 exports, prefix mspeech_capture_).
CAPTURE_ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "create": [CAPTURE_AUDIO_CB, CAPTURE_EVENT_CB, P, c.POINTER(c.c_void_p)],
    "start": [P, c.c_char_p],
    "stop": [P],
    "stop_ex": [P, c.c_int32],
    "destroy": [P],
    "check_permissions": [c.c_char_p, c.c_int32],
}

# Keep entry-by-entry parity with src/mspeech_sdk/mspeech_transfer.py (15 exports, ABI2).
TRANSFER_ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "create": [P, TRANSFER_EVENT_CB, P, c.POINTER(c.c_void_p)],
    "continue": [P, c.c_char_p],
    "start": [P, c.c_char_p],
    "cancel": [P],
    "status": [P, c.c_char_p, c.c_int32],
    "destroy": [P],
    "notify_device_action": [P, c.c_char_p, c.c_int32, c.c_int32],
    "notify_device_action_correlated": [P, c.c_char_p, c.c_int32, c.c_int32, c.c_uint32],
    "capability": [c.c_char_p, c.c_int32],
    "notify_device_disconnected": [P, c.c_char_p],
    "query_unsynced_count": [P, c.c_char_p, c.c_int32, c.POINTER(c.c_int64)],
    "notify_unsynced_count": [P, c.c_char_p, c.c_int64],
    "mark_deleted_local": [P, c.c_char_p, c.c_char_p, c.c_int32],
    "synced_names": [P, c.c_char_p, c.c_int32],
    "is_synced": [P, c.c_char_p, c.c_char_p, c.POINTER(c.c_int32)],
}

_VOICE_KINDS = ("iat", "aiui", "rtasr", "ost")

# Synchronous interface output buffer retry: lower bound _OUT_INITIAL (starting point scaled by input estimate, see
# _estimate_out_size), double and retry on -25 (insufficient buffer), upper bound _OUT_MAX
# (large outputs such as table excel_base64; the official binding's OCR upper limit is aligned at 4MB).
_OUT_INITIAL = 256 * 1024
_OUT_MAX = 4 * 1024 * 1024
_BUFFER_TOO_SMALL = -25


def _utf8(value, name: str) -> bytes:
    """Strictly encode to UTF-8 bytes (raise TypeError for non-str, avoiding None silently becoming b"None")."""
    if not isinstance(value, str):
        raise TypeError(f"{name} must be str, got {type(value).__name__}")
    return value.encode("utf-8")


def _json_bytes(value):
    """dict → UTF-8 JSON; str → UTF-8; None → None (left to the library-side default value/NULL)."""
    if value is None:
        return None
    if isinstance(value, str):
        return value.encode("utf-8")
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def _estimate_out_size(text_bytes: bytes) -> int:
    """Estimate the output buffer from input bytes: max(256KB, input*8 + 4096) (headroom for JSON escaping expansion)."""
    return max(_OUT_INITIAL, len(text_bytes) * 8 + 4096)


def demo_dir() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent


def _sdk_candidates() -> list[pathlib.Path]:
    candidates = []
    env = os.environ.get("MSPEECH_SDK_DIR")
    if env:
        candidates.append(pathlib.Path(env))
    root = demo_dir()
    repo = root.parent
    candidates += [
        repo / "sdk",
        root / "mspeech_sdk",
        root.parent / "mspeech_sdk",
    ]
    return candidates


def locate_sdk_dir() -> pathlib.Path:
    """Return the artifact directory containing `<os>_<arch>/<device_manager>`; raise FileNotFoundError when not found."""
    tried = []
    for path in _sdk_candidates():
        tried.append(path)
        lib = path / _PLATFORM_SUBDIR / _DEVICE_MANAGER_LIB
        if lib.is_file():
            return path
    raise FileNotFoundError(
        f"未找到 {_DEVICE_MANAGER_LIB}；已尝试: {[str(p) for p in tried]}"
    )


def ble_library_path(sdk_dir) -> pathlib.Path:
    """Path to the BLE sibling library (determines `enable_ble`: USB-only artifacts do not contain this library)."""
    name = {
        "macos": "libmspeech_ble.dylib",
        "linux": "libmspeech_ble.so",
    }.get(_PLATFORM_SUBDIR.split("_", 1)[0], "mspeech_ble.dll")
    return pathlib.Path(sdk_dir) / _PLATFORM_SUBDIR / name


def has_ble_library(sdk_dir) -> bool:
    """Whether the artifact contains the BLE library; returns False for USB-only builds."""
    return ble_library_path(sdk_dir).is_file()


_WINDOWS_DLL_DIRS = []


def _prepare_windows_search_path(sdk_dir) -> None:
    """Windows: add the artifact directory to PATH / DLL search directories.

    device_manager loads sibling libraries with `libloading::Library::new` (LoadLibraryExW flags=0),
    but the default search path of Python 3.8+ does not include that directory, so the
    libusb-1.0.dll dependency of mspeech_usb.dll fails to resolve.
    """
    if os.name != "nt":
        return
    platform_dir = str(pathlib.Path(sdk_dir) / _PLATFORM_SUBDIR)
    os.environ["PATH"] = platform_dir + os.pathsep + os.environ.get("PATH", "")
    try:
        handle = os.add_dll_directory(platform_dir)
    except (AttributeError, OSError):
        return
    # The handle must stay alive, otherwise the directory is removed from the search path.
    _WINDOWS_DLL_DIRS.append(handle)


class DeviceManagerLib:
    """device_manager C ABI bindings (externally only create/start + callbacks + property read/write are needed)."""

    def __init__(self, sdk_dir: pathlib.Path | str | None = None):
        self._callbacks = {}
        self.sdk_dir = pathlib.Path(sdk_dir) if sdk_dir else locate_sdk_dir()
        # device_manager reads this variable at create time to load the five sibling libraries; it must be set before create.
        os.environ["MSPEECH_SDK_DIR"] = str(self.sdk_dir)
        _prepare_windows_search_path(self.sdk_dir)
        lib_path = self.sdk_dir / _PLATFORM_SUBDIR / _DEVICE_MANAGER_LIB
        self._lib = _cdll(str(lib_path))
        self._bind()

    def _bind(self):
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_dm_{name}")
            fn.argtypes = argtypes
            fn.restype = c.c_int32

    def abi_version(self) -> int:
        return self._lib.mspeech_dm_abi_version()

    def build_info(self) -> dict:
        """Build/channel information (channel, version, VID/PID, BLE name, whether overridden by runtime environment variables)."""
        buf = c.create_string_buffer(4096)
        ret = self._lib.mspeech_dm_build_info_json(buf, len(buf))
        if ret != 0:
            return {}
        return json.loads(buf.value.decode("utf-8"))

    def create(self, config: DmConfig, callback, user=None):
        cb = _DM_CB(callback)
        handle = c.c_void_p()
        ret = self._lib.mspeech_dm_create(c.byref(config), cb, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"dm create failed: {ret}: {self.last_error()}")
        # Callback ownership is held per handle: the Rust side keeps the raw function pointers, and the Python side must not release them early.
        self._callbacks[handle.value] = cb
        return handle

    def start(self, handle) -> int:
        return self._lib.mspeech_dm_start(handle)

    def stop(self, handle) -> int:
        return self._lib.mspeech_dm_stop(handle)

    def destroy(self, handle) -> int:
        ret = self._lib.mspeech_dm_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    # ---- Snapshot ----
    def list_devices(self, handle):
        buf = c.create_string_buffer(65536)
        ret = self._lib.mspeech_dm_list_devices_json(handle, buf, len(buf))
        if ret < 0:
            return None
        return json.loads(buf.value.decode("utf-8"))

    def get_all_devices_json(self) -> dict:
        """Process-wide snapshot of all devices `{key: {product_no?, mac?}}`."""
        size = 64 * 1024
        buf = c.create_string_buffer(size)
        ret = self._lib.mspeech_dm_get_all_devices_json(buf, size)
        if ret != 0:
            raise RuntimeError(f"get_all_devices_json failed: {ret}: {self.last_error()}")
        return json.loads(buf.value.decode("utf-8"))

    def get_device_info(self, handle, key: str):
        buf = c.create_string_buffer(65536)
        ret = self._lib.mspeech_dm_get_device_info_json(handle, key.encode(), buf, len(buf))
        if ret < 0:
            return None
        return json.loads(buf.value.decode("utf-8"))

    def refresh(self, handle, key: str) -> int:
        return self._lib.mspeech_dm_refresh_device_info(handle, key.encode())

    def get_unsynced_file_count(self, handle, key) -> int:
        return self._lib.mspeech_dm_get_unsynced_file_count(handle, _key_bytes(key))

    def device_count(self, handle) -> int:
        return self._lib.mspeech_dm_device_count(handle)

    # ---- Session connect / disconnect (key uniformly encoded as UTF-8 bytes) ----
    def connect(self, handle, key: str) -> int:
        return self._lib.mspeech_dm_connect(handle, _key_bytes(key))

    def disconnect(self, handle, key: str) -> int:
        """Disconnect a session (for a t2 sub-device this sends REMOVE_DEVICE).

        After argtypes is set, ctypes' `c_char_p` accepts only bytes: passing `str` directly
        raises `argument 2: TypeError: wrong type`.
        """
        return self._lib.mspeech_dm_disconnect(handle, _key_bytes(key))

    # ---- Recording control (key uniformly encoded as UTF-8 bytes; recording reports PCM via the 1002 event) ----
    def start_record(self, handle, key) -> int:
        return self._lib.mspeech_dm_start_record(handle, _key_bytes(key))

    def stop_record(self, handle, key) -> int:
        return self._lib.mspeech_dm_stop_record(handle, _key_bytes(key))

    # ---- Scalar property setters (key uniformly encoded as UTF-8 bytes) ----
    def set_dpi(self, handle, key: str, value: int) -> int:
        return self._lib.mspeech_dm_set_dpi(handle, key.encode(), int(value))

    def set_polling_rate(self, handle, key: str, value: int) -> int:
        return self._lib.mspeech_dm_set_polling_rate(handle, key.encode(), int(value))

    def set_sleep_time(self, handle, key: str, value: int) -> int:
        return self._lib.mspeech_dm_set_sleep_time(handle, key.encode(), int(value))

    def set_led_intensity(self, handle, key: str, index: int, value: int) -> int:
        return self._lib.mspeech_dm_set_led_intensity(handle, key.encode(), index, value)

    # ---- Composite parameter convenience methods ----
    def set_led_rgb(self, handle, key: str, led_type: int, duration: int, rgb: bytes) -> int:
        data = (c.c_uint8 * len(rgb)).from_buffer_copy(rgb) if rgb else (c.c_uint8 * 0)()
        return self._lib.mspeech_dm_set_led_rgb(handle, key.encode(), led_type, duration, data, len(rgb))

    def set_custom_key(self, handle, key: str, custom_type: int, key_index: int,
                       key_type: int = 0, data: bytes = b"") -> int:
        buf = (c.c_uint8 * len(data)).from_buffer_copy(data) if data else (c.c_uint8 * 0)()
        return self._lib.mspeech_dm_set_custom_key(
            handle, key.encode(), custom_type, key_index, key_type, buf, len(data))

    def scan_dongle_device(self, handle, key: str, timer_ms: int, rssi: int) -> int:
        mac6 = (c.c_uint8 * 6)(*([0] * 6))
        return self._lib.mspeech_dm_scan_dongle_device(handle, key.encode(), mac6, timer_ms, rssi)

    def connect_dongle_device(self, handle, key: str, mac6: bytes) -> int:
        buf = (c.c_uint8 * 6).from_buffer_copy(bytes(mac6)[:6])
        return self._lib.mspeech_dm_connect_dongle_device(handle, key.encode(), buf)

    def remove_dongle_device(self, handle, key: str, mac6: bytes) -> int:
        buf = (c.c_uint8 * 6).from_buffer_copy(bytes(mac6)[:6])
        return self._lib.mspeech_dm_remove_dongle_device(handle, key.encode(), buf)

    def reset_dongle_device(self, handle, key: str) -> int:
        """Clear all pairing information of the receiver in one call (sub-device macs excluded; offline devices are also removed)."""
        return self._lib.mspeech_dm_reset_dongle_device(handle, key.encode())

    def last_error(self) -> str:
        buf = c.create_string_buffer(256)
        self._lib.mspeech_dm_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def __getattr__(self, item):
        if item.startswith("_"):
            raise AttributeError(item)
        fn = getattr(self._lib, f"mspeech_dm_{item}", None)
        if fn is None:
            raise AttributeError(item)
        return fn


class VoiceLib:
    """Speech library (iat/aiui/rtasr/ost; the demo uses iat and aiui).

    The handle returned by `create` is a `c_void_p`; callback ownership is held per handle,
    and the Python side must not release it early (references are removed synchronously on destroy).
    """

    def __init__(self, sdk_dir: pathlib.Path | str | None = None):
        self._callbacks = {}
        self.sdk_dir = pathlib.Path(sdk_dir) if sdk_dir else locate_sdk_dir()
        # The spark side locates the same dm library file via this variable (dlopen deduplication relies on the same path).
        os.environ["MSPEECH_SDK_DIR"] = str(self.sdk_dir)
        lib_path = self.sdk_dir / _PLATFORM_SUBDIR / _platform_lib("mspeech_voice")
        self._lib = _cdll(str(lib_path))
        self._bind()

    def _bind(self):
        for name, argtypes in VOICE_ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_voice_{name}")
            fn.argtypes = argtypes
            fn.restype = c.c_int32

    def _fn(self, kind: str, op: str):
        if kind not in _VOICE_KINDS:
            raise ValueError(f"unknown kind: {kind!r}; expected one of {_VOICE_KINDS}")
        return getattr(self._lib, f"mspeech_voice_{kind}_{op}")

    def abi_version(self) -> int:
        return self._lib.mspeech_voice_abi_version()

    def create(self, kind: str, config: dict, callback, user=None):
        """kind ∈ {"iat","aiui","rtasr","ost"}; config is a JSON-serializable dict; returns handle.

        `user` is the session identity (an int token or None), passed through as `c_void_p` and
        returned unchanged as the third callback argument; the default None keeps existing calls compatible.
        """
        cb = VOICE_CB(callback)
        handle = c.c_void_p()
        ret = self._fn(kind, "create")(
            json.dumps(config, ensure_ascii=False).encode("utf-8"), cb, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"{kind} create failed: {ret}: {self.last_error()}")
        self._callbacks[handle.value] = cb
        return handle

    def start(self, kind: str, handle) -> int:
        return self._fn(kind, "start")(handle)

    def put_audio(self, kind: str, handle, data: bytes) -> int:
        """Copy a segment of 16k/16bit mono PCM into the queue (also callable in Idle; cleared on start)."""
        buf = (c.c_uint8 * len(data)).from_buffer_copy(data)
        return self._fn(kind, "put_audio")(handle, buf, len(data))

    def end(self, kind: str, handle) -> int:
        """Send the tail frame and trigger the final result (reported asynchronously via callback)."""
        return self._fn(kind, "end")(handle)

    def stop(self, kind: str, handle) -> int:
        """Wait for the session to exit (15s limit); returns -21 if not running."""
        return self._fn(kind, "stop")(handle)

    def destroy(self, kind: str, handle) -> int:
        ret = self._fn(kind, "destroy")(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_voice_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")


class TranslatorLib:
    """Translation library (detect/translate_mt/at; the demo uses only translate_mt)."""

    def __init__(self, sdk_dir: pathlib.Path | str | None = None):
        self.sdk_dir = pathlib.Path(sdk_dir) if sdk_dir else locate_sdk_dir()
        os.environ["MSPEECH_SDK_DIR"] = str(self.sdk_dir)
        lib_path = self.sdk_dir / _PLATFORM_SUBDIR / _platform_lib("mspeech_translator")
        self._lib = _cdll(str(lib_path))
        self._bind()

    def _bind(self):
        for name, argtypes in TRANSLATOR_ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_tr_{name}")
            fn.argtypes = argtypes
            fn.restype = c.c_int32

    def abi_version(self) -> int:
        return self._lib.mspeech_tr_abi_version()

    def _sync_json(self, name: str, *args, initial=None):
        """Call the synchronous JSON output interface; returns `(code, dict)`.

        The output buffer starts from an input-based estimate (see `_estimate_out_size`); on `-25` (insufficient buffer)
        retry with doubled size up to 4MB; on `-30` (cloud failure) / `-31` (missing authentication) the Rust side still writes
        fallback JSON, which is parsed and returned as usual.
        """
        fn = getattr(self._lib, f"mspeech_tr_{name}")
        size = _OUT_INITIAL if initial is None else initial
        while True:
            buf = c.create_string_buffer(size)
            code = fn(*args, buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            # On the Rust side, -25 occurs after the network request completes, so a doubled retry = repeating one full translation call;
            # Therefore the initial buffer is enlarged from an input estimate (see _estimate_out_size) to minimize retries.
            if size >= _OUT_MAX:
                raise RuntimeError(
                    f"mspeech_tr_{name} 输出超过 {size} 字节: {self.last_error()}")
            size = min(size * 2, _OUT_MAX)
        text = buf.value.decode("utf-8", "replace")
        try:
            payload = json.loads(text) if text else {}
        except ValueError:
            payload = {}
        return code, payload

    def translate_mt(self, text: str, t_from: str, t_to: str):
        """Machine translation (synchronous blocking, automatic internal segmentation); returns `(code, dict)`.

        code 0 means success; on -30/-31 the dict is the fallback
        `{"dst":[],"translate_whole":"translate error"}`.
        """
        text_bytes = _utf8(text, "text")
        return self._sync_json(
            "translate_mt", text_bytes,
            _utf8(t_from, "t_from"), _utf8(t_to, "t_to"),
            initial=_estimate_out_size(text_bytes))

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_tr_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")


class TtsLib:
    """Speech synthesis library (voices / synthesize only / synthesize and play; dual event + audio callbacks).

    The handle returned by `create` is a `c_void_p`; event/audio callback ownership is held per handle,
    and the Python side must not release it early (references are removed synchronously on destroy).
    """

    def __init__(self, sdk_dir: pathlib.Path | str | None = None):
        self._callbacks = {}
        self.sdk_dir = pathlib.Path(sdk_dir) if sdk_dir else locate_sdk_dir()
        # The spark side locates the same dm library file via this variable (dlopen deduplication relies on the same path).
        os.environ["MSPEECH_SDK_DIR"] = str(self.sdk_dir)
        lib_path = self.sdk_dir / _PLATFORM_SUBDIR / _platform_lib("mspeech_tts")
        self._lib = _cdll(str(lib_path))
        self._bind()

    def _bind(self):
        for name, argtypes in TTS_ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_tts_{name}")
            fn.argtypes = argtypes
            fn.restype = c.c_int32

    def abi_version(self) -> int:
        return self._lib.mspeech_tts_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_tts_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def get_speakers_json(self, request=None):
        """Synchronously fetch the voice configuration JSON; returns `(code, dict)`.

        The output buffer starts at `_OUT_INITIAL` (256KB) and retries with doubled size on `-25` (insufficient buffer) up to
        4MB; `request` is dict/JSON text or None (default request); network failures are absorbed by the library's built-in
        20-voice fallback (still returns 0).

        Buffer strategy note: the official binding (src/mspeech_sdk/mspeech_tts.py) uses
        64KB→1MB; here the translator pattern's 256KB→4MB is reused, a deliberate
        enlargement on the UIdemo side (a conservative strategy for distributed demo environments); the interface semantics (-25 doubled retry) match the official one.
        """
        req = _json_bytes(request)
        size = _OUT_INITIAL
        while True:
            buf = c.create_string_buffer(size)
            code = self._lib.mspeech_tts_get_speakers_json(req, buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            if size >= _OUT_MAX:
                raise RuntimeError(
                    f"mspeech_tts_get_speakers_json 输出超过 {size} 字节: {self.last_error()}")
            size = min(size * 2, _OUT_MAX)
        text = buf.value.decode("utf-8", "replace")
        try:
            payload = json.loads(text) if text else {}
        except ValueError:
            payload = {}
        return code, payload

    def create(self, config=None, event_cb=None, audio_cb=None, user=None):
        """Create a TTS handle; `event_cb` is required, `audio_cb` is only needed in start mode (may be None).

        `config` is dict/JSON text or None (default); `user` is passed through as `c_void_p` to
        the third callback argument; returns handle.
        """
        cb = TTS_EVENT_CB(event_cb)
        audio = None if audio_cb is None else TTS_AUDIO_CB(audio_cb)
        handle = c.c_void_p()
        ret = self._lib.mspeech_tts_create(
            _json_bytes(config), cb, audio, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"tts create failed: {ret}: {self.last_error()}")
        # Callback ownership is held per handle: the Rust side stores the raw function pointer, and the Python side must not release it early.
        self._callbacks[handle.value] = (cb, audio)
        return handle

    def start(self, handle, request) -> int:
        """Synthesize only: PCM is returned via the audio callback (not played); the request contains text + speaker_index/vcn."""
        return self._lib.mspeech_tts_start(handle, _json_bytes(request))

    def play(self, handle, request) -> int:
        """Synthesize and play (library-internal global player, automatically preempts current playback)."""
        return self._lib.mspeech_tts_play(handle, _json_bytes(request))

    def audition(self, handle, speaker_index: int, text=None) -> int:
        """Audition a voice; when `text` is None, that voice's audition_text is used."""
        payload = None if text is None else _utf8(text, "text")
        return self._lib.mspeech_tts_audition(handle, int(speaker_index), payload)

    def pause_playback(self) -> int:
        return self._lib.mspeech_tts_pause_playback()

    def resume_playback(self) -> int:
        return self._lib.mspeech_tts_resume_playback()

    def stop(self, handle) -> int:
        """Stop this handle (returns -21 when neither synthesis nor playback is active)."""
        return self._lib.mspeech_tts_stop(handle)

    def destroy(self, handle) -> int:
        ret = self._lib.mspeech_tts_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def callback_count(self) -> int:
        return len(self._callbacks)


class OcrLib:
    """OCR library (three synchronous modes general/translate/table + document handle; the demo uses all four modes).

    The handle returned by `document_create` is a `c_void_p`; callback ownership is held per handle,
    and the Python side must not release it early (references are removed synchronously on destroy; a single destroy call is not idempotent).

    Synchronous interface failure semantics: `general`/`translate`/`table` failure paths perform **zero writes** (unlike the
    translator binding's fallback JSON) and return `(code, {})`; determine the error by `code`;
    on `-25` (insufficient buffer) retry with a doubled buffer (this resends the full request once; the starting point is already enlarged based on the input).
    """

    def __init__(self, sdk_dir: pathlib.Path | str | None = None):
        self._callbacks = {}
        self.sdk_dir = pathlib.Path(sdk_dir) if sdk_dir else locate_sdk_dir()
        # The spark side locates the same dm library file via this variable (dlopen deduplication relies on the same path).
        os.environ["MSPEECH_SDK_DIR"] = str(self.sdk_dir)
        lib_path = self.sdk_dir / _PLATFORM_SUBDIR / _platform_lib("mspeech_ocr")
        self._lib = _cdll(str(lib_path))
        self._bind()

    def _bind(self):
        for name, argtypes in OCR_ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_ocr_{name}")
            fn.argtypes = argtypes
            fn.restype = c.c_int32

    def abi_version(self) -> int:
        return self._lib.mspeech_ocr_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_ocr_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    @staticmethod
    def _request_bytes(request) -> bytes:
        """Request dict/JSON text → UTF-8 bytes; other types raise TypeError."""
        if not isinstance(request, (dict, str)):
            raise TypeError(f"request must be dict or str, got {type(request).__name__}")
        return _json_bytes(request)

    def _sync_json(self, name: str, request):
        """Call the synchronous JSON output interface; returns `(code, dict)`.

        The output buffer starts from an input-based estimate (see `_estimate_out_size`); on `-25` (insufficient buffer)
        retry with doubled size up to the 4MB limit (table excel_base64 may be large; the official binding is already aligned);
        failure paths (-13/-29/-30/-31/-12/-99) perform **zero writes**, and `payload` is `{}`
        (consistent with the official binding; the translator's fallback JSON semantics do not apply).
        """
        request_bytes = self._request_bytes(request)
        fn = getattr(self._lib, f"mspeech_ocr_{name}")
        size = _estimate_out_size(request_bytes)
        while True:
            buf = c.create_string_buffer(size)
            code = fn(request_bytes, buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            if size >= _OUT_MAX:
                raise RuntimeError(
                    f"mspeech_ocr_{name} 输出超过 {size} 字节: {self.last_error()}")
            size = min(size * 2, _OUT_MAX)
        payload = {}
        if code == 0:
            text = buf.value.decode("utf-8", "replace")
            try:
                payload = json.loads(text) if text else {}
            except ValueError:
                payload = {}
        return code, payload

    def general(self, request):
        """General OCR (synchronous blocking); returns `(code, dict)`: `{"text","paragraphs"}`."""
        return self._sync_json("general", request)

    def translate(self, request):
        """chat_ocr recognition + translation (synchronous blocking); returns `(code, dict)`: `{"items"}`."""
        return self._sync_json("translate", request)

    def table(self, request):
        """Table OCR (synchronous blocking); returns `(code, dict)`: `{"cells","excel_base64",...}`."""
        return self._sync_json("table", request)

    def document_create(self, callback, user=None):
        """Create a document OCR handle (callback `fn(kind, json, user)`); returns handle."""
        cb = OCR_CB(callback)
        handle = c.c_void_p()
        ret = self._lib.mspeech_ocr_document_create(cb, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"ocr document create failed: {ret}: {self.last_error()}")
        self._callbacks[handle.value] = cb
        return handle

    def document_start(self, handle, request) -> int:
        """Start document OCR asynchronously (returns immediately after authentication passes); calling start again while running → -28."""
        return self._lib.mspeech_ocr_document_start(handle, self._request_bytes(request))

    def document_cancel(self, handle) -> int:
        """Cancel document OCR (returns immediately; Idle → -21); the result is finalized asynchronously with ERROR(-21)."""
        return self._lib.mspeech_ocr_document_cancel(handle)

    def document_destroy(self, handle) -> int:
        """Release the handle (single call; may be called from within a callback); removes the callback reference synchronously."""
        ret = self._lib.mspeech_ocr_document_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def callback_count(self) -> int:
        return len(self._callbacks)


class ClipboardLib:
    """Clipboard library (text / PNG write, read, backup and restore, clear, change count, and text delivery)."""

    def __init__(self, sdk_dir: pathlib.Path | str | None = None):
        self.sdk_dir = pathlib.Path(sdk_dir) if sdk_dir else locate_sdk_dir()
        lib_path = self.sdk_dir / _PLATFORM_SUBDIR / _platform_lib("mspeech_clipboard")
        self._lib = _cdll(str(lib_path))
        self._bind()

    def _bind(self):
        for name, argtypes in CLIPBOARD_ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_clipboard_{name}")
            fn.argtypes = argtypes
            fn.restype = c.c_int32

    def abi_version(self) -> int:
        return self._lib.mspeech_clipboard_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_clipboard_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def write_text(self, text) -> int:
        """Write text to the system clipboard; returns an error code (non-str raises TypeError)."""
        return self._lib.mspeech_clipboard_write_text(_utf8(text, "text"))

    def read_text(self) -> str:
        """Read system clipboard text; returns an empty string when there is no text content; raises RuntimeError on failure."""
        size = _OUT_INITIAL
        while True:
            buf = c.create_string_buffer(size)
            code = self._lib.mspeech_clipboard_read_text(buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            if size >= _OUT_MAX:
                raise RuntimeError(
                    f"mspeech_clipboard_read_text 输出超过 {size} 字节: {self.last_error()}")
            size = min(size * 2, _OUT_MAX)
        if code != 0:
            raise RuntimeError(
                f"clipboard read_text failed: {code}: {self.last_error()}")
        return buf.value.decode("utf-8", "replace")

    def write_png(self, data) -> int:
        """Write PNG image bytes; empty data is rejected (-13)."""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError(f"data must be bytes, got {type(data).__name__}")
        buf = ((c.c_uint8 * len(data)).from_buffer_copy(bytes(data))
               if data else (c.c_uint8 * 0)())
        return self._lib.mspeech_clipboard_write_png(buf, len(data))

    def backup(self) -> int:
        return self._lib.mspeech_clipboard_backup()

    def restore(self) -> int:
        return self._lib.mspeech_clipboard_restore()

    def clear(self) -> int:
        return self._lib.mspeech_clipboard_clear()

    def change_count(self) -> int:
        return self._lib.mspeech_clipboard_change_count()

    def deliver_text(self, text, mode_json=None) -> int:
        """Deliver text to the current foreground application; `mode_json` is dict/JSON text or None."""
        return self._lib.mspeech_clipboard_deliver_text(
            _utf8(text, "text"), _json_bytes(mode_json))


class SelectionLib:
    """Text-selection library (synchronous capture + global monitor handle + permission query).

    The handle returned by `monitor_create` is a `c_void_p`; callback ownership is held per handle,
    and the Python side must not release it early (references are removed synchronously on destroy).
    """

    def __init__(self, sdk_dir: pathlib.Path | str | None = None):
        self._callbacks = {}
        self.sdk_dir = pathlib.Path(sdk_dir) if sdk_dir else locate_sdk_dir()
        lib_path = self.sdk_dir / _PLATFORM_SUBDIR / _platform_lib("mspeech_selection")
        self._lib = _cdll(str(lib_path))
        self._bind()

    def _bind(self):
        for name, argtypes in SELECTION_ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_selection_{name}")
            fn.argtypes = argtypes
            fn.restype = c.c_int32
        for name, argtypes in SELECTION_OPTIONAL_ARGTYPES.items():
            try:
                fn = getattr(self._lib, f"mspeech_selection_{name}")
            except AttributeError:
                continue
            fn.argtypes = argtypes
            fn.restype = c.c_int32

    def abi_version(self) -> int:
        return self._lib.mspeech_selection_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_selection_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def _out_json(self, name: str) -> dict:
        """Call the JSON output interface; returns a dict on success, raises RuntimeError on failure."""
        fn = getattr(self._lib, f"mspeech_selection_{name}")
        size = _OUT_INITIAL
        while True:
            buf = c.create_string_buffer(size)
            code = fn(buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            if size >= _OUT_MAX:
                raise RuntimeError(
                    f"mspeech_selection_{name} 输出超过 {size} 字节: {self.last_error()}")
            size = min(size * 2, _OUT_MAX)
        if code != 0:
            raise RuntimeError(f"selection {name} failed: {code}: {self.last_error()}")
        text = buf.value.decode("utf-8", "replace")
        try:
            return json.loads(text) if text else {}
        except ValueError:
            raise RuntimeError(f"selection {name} 返回非法 JSON: {text!r}") from None

    def get_text(self) -> dict:
        """Synchronous word capture (AX → clipboard fallback); text is an empty string when no text is selected."""
        return self._out_json("get_text")

    def check_permissions(self) -> dict:
        """Returns `{"accessibility":bool,"input_monitoring":bool}`."""
        return self._out_json("check_permissions")

    def monitor_create(self, callback, user=None):
        """Create a listener handle (pure in-memory operation, does not start listening); callback `fn(json, user)`.

        `callback` is required; `None` is equivalent to a NULL callback (constructs a null pointer with no args, the library returns -13).
        """
        cb = SELECTION_CB() if callback is None else SELECTION_CB(callback)
        handle = c.c_void_p()
        ret = self._lib.mspeech_selection_monitor_create(cb, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"selection monitor create failed: {ret}: {self.last_error()}")
        self._callbacks[handle.value] = cb
        return handle

    def monitor_start(self, handle) -> int:
        return self._lib.mspeech_selection_monitor_start(handle)

    def monitor_stop(self, handle) -> int:
        return self._lib.mspeech_selection_monitor_stop(handle)

    def monitor_destroy(self, handle) -> int:
        ret = self._lib.mspeech_selection_monitor_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def record_focus_range(self) -> int:
        """Record the AX selection range of the focused element (macOS only); older libraries without the symbol return -26."""
        fn = getattr(self._lib, "mspeech_selection_record_focus_range", None)
        return -26 if fn is None else fn()

    def restore_focus_range(self) -> int:
        """Restore the most recently recorded AX selection range (macOS only); older libraries without the symbol return -26."""
        fn = getattr(self._lib, "mspeech_selection_restore_focus_range", None)
        return -26 if fn is None else fn()

    @contextlib.contextmanager
    def monitor(self, callback, user=None):
        """Listener handle lifecycle context manager: enter creates, exit destroys (stops automatically)."""
        handle = self.monitor_create(callback, user)
        try:
            yield handle
        finally:
            self.monitor_destroy(handle)

    def callback_count(self) -> int:
        return len(self._callbacks)


class CaptureLib:
    """Capture library (mic / loopback / mix; audio + event dual callbacks; permission query).

    The handle returned by `create` is `c_void_p`; ownership of both callbacks (audio/event) is held per handle,
    and the Python side must not release them early (references are removed synchronously on destroy).
    """

    _SOURCES = ("mic", "loopback", "mix")

    def __init__(self, sdk_dir: pathlib.Path | str | None = None):
        self._callbacks = {}
        self.sdk_dir = pathlib.Path(sdk_dir) if sdk_dir else locate_sdk_dir()
        lib_path = self.sdk_dir / _PLATFORM_SUBDIR / _platform_lib("mspeech_capture")
        self._lib = _cdll(str(lib_path))
        self._bind()

    def _bind(self):
        for name, argtypes in CAPTURE_ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_capture_{name}")
            fn.argtypes = argtypes
            fn.restype = c.c_int32

    def abi_version(self) -> int:
        return self._lib.mspeech_capture_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_capture_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def check_permissions(self) -> dict:
        """Return `{"microphone":"granted|denied|unknown","screen_capture":...}`."""
        size = 1024
        while True:
            buf = c.create_string_buffer(size)
            code = self._lib.mspeech_capture_check_permissions(buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            if size >= _OUT_MAX:
                raise RuntimeError(
                    f"mspeech_capture_check_permissions 输出超过 {size} 字节: {self.last_error()}")
            size = min(size * 2, _OUT_MAX)
        if code != 0:
            raise RuntimeError(
                f"capture check_permissions failed: {code}: {self.last_error()}")
        text = buf.value.decode("utf-8", "replace")
        try:
            return json.loads(text) if text else {}
        except ValueError:
            raise RuntimeError(f"capture check_permissions 返回非法 JSON: {text!r}") from None

    def _config_bytes(self, source):
        """Capture source → config_json bytes; None → None; short names like `"mic"` are automatically converted to JSON."""
        if source is None:
            return None
        if isinstance(source, str):
            if source in self._SOURCES:
                return json.dumps({"source": source}).encode("utf-8")
            return source.encode("utf-8")
        return json.dumps(source, ensure_ascii=False).encode("utf-8")

    def create(self, audio_cb, event_cb=None, user=None):
        """Register audio/event callbacks and create a capture handle (pure in-memory operation, does not start capture).

        `audio_cb` is required (None is equivalent to a NULL callback, constructs a null pointer with no args, the library returns -13);
        `event_cb` may be None (events are silently discarded).
        """
        cb = CAPTURE_AUDIO_CB() if audio_cb is None else CAPTURE_AUDIO_CB(audio_cb)
        # CFUNCTYPE parameters do not accept None: a NULL event callback must use a null pointer instance constructed with no args.
        event = CAPTURE_EVENT_CB() if event_cb is None else CAPTURE_EVENT_CB(event_cb)
        handle = c.c_void_p()
        ret = self._lib.mspeech_capture_create(cb, event, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"capture create failed: {ret}: {self.last_error()}")
        # Callback ownership is held per handle: the Rust side stores the raw function pointer, and the Python side must not release it early.
        self._callbacks[handle.value] = (cb, event)
        return handle

    def start(self, handle, source=None) -> int:
        """Start capture (`source` is `mic|loopback|mix` / dict / JSON text / None)."""
        return self._lib.mspeech_capture_start(handle, self._config_bytes(source))

    def stop(self, handle) -> int:
        return self._lib.mspeech_capture_stop(handle)

    def stop_ex(self, handle, timeout_ms: int = 0) -> int:
        return self._lib.mspeech_capture_stop_ex(handle, timeout_ms)

    def destroy(self, handle) -> int:
        ret = self._lib.mspeech_capture_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def callback_count(self) -> int:
        return len(self._callbacks)


class TransferLib:
    """Fast transfer library (WiFi FTP hotspot upload / wired MD-REC direct copy; event callback + handle lifecycle).

    The handle returned by `create` is `c_void_p`; ownership of the event callback is held per handle,
    and the Python side must not release it early (references are removed synchronously on destroy; destroy is single-shot semantics).

    `create`'s `dm_handle` receives a DeviceManagerLib handle (`c_void_p`) so that wifi mode
    can enable the device hotspot via a dm command; for wired mode it may be None. For the event JSON schema and error code
    semantics see the `src/mspeech_sdk/mspeech_transfer.py` module docs (same implementation on the Rust side).
    """

    def __init__(self, sdk_dir: pathlib.Path | str | None = None):
        self._callbacks = {}
        self.sdk_dir = pathlib.Path(sdk_dir) if sdk_dir else locate_sdk_dir()
        lib_path = self.sdk_dir / _PLATFORM_SUBDIR / _platform_lib("mspeech_transfer")
        self._lib = _cdll(str(lib_path))
        self._bind()

    def _bind(self):
        for name, argtypes in TRANSFER_ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_transfer_{name}")
            fn.argtypes = argtypes
            fn.restype = c.c_int32

    def abi_version(self) -> int:
        return self._lib.mspeech_transfer_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_transfer_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    @staticmethod
    def _config_bytes(config):
        """start config dict/JSON text → UTF-8 bytes; None → None (library returns -13)."""
        if config is None:
            return None
        if isinstance(config, str):
            return config.encode("utf-8")
        if isinstance(config, dict):
            return json.dumps(config, ensure_ascii=False).encode("utf-8")
        raise TypeError(f"config must be dict or str, got {type(config).__name__}")

    def create(self, callback, dm_handle=None, user=None):
        """Create a transfer handle (pure in-memory operation, does not start transfer); returns the handle.

        `callback` is required (None is equivalent to a NULL callback, constructs a null pointer with no args, the library returns -13);
        `dm_handle` receives a DeviceManagerLib handle (required in wifi mode), None → NULL.
        """
        cb = TRANSFER_EVENT_CB() if callback is None else TRANSFER_EVENT_CB(callback)
        handle = c.c_void_p()
        ret = self._lib.mspeech_transfer_create(dm_handle, cb, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"transfer create failed: {ret}: {self.last_error()}")
        self._callbacks[handle.value] = cb
        return handle

    def start(self, handle, config) -> int:
        """Start transfer (async worker; progress via event callback); returns an error code (-13/-28/-30, etc.)."""
        return self._lib.mspeech_transfer_start(handle, self._config_bytes(config))

    def continue_transfer(self, handle, files=None) -> int:
        return self._lib.mspeech_transfer_continue(handle, json.dumps(files).encode("utf-8"))

    def cancel(self, handle) -> int:
        """Cooperatively cancel the current task; returns -21 when Idle (no running task)."""
        return self._lib.mspeech_transfer_cancel(handle)

    def status(self, handle) -> dict:
        """Query the current task snapshot; returns `{}` when there is no task; raises RuntimeError on failure.

        `-25` (insufficient buffer, zero bytes written) doubles the buffer and retries up to `_OUT_MAX`.
        """
        size = _OUT_INITIAL
        while True:
            buf = c.create_string_buffer(size)
            code = self._lib.mspeech_transfer_status(handle, buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            if size >= _OUT_MAX:
                raise RuntimeError(
                    f"mspeech_transfer_status 输出超过 {size} 字节: {self.last_error()}")
            size = min(size * 2, _OUT_MAX)
        if code != 0:
            raise RuntimeError(f"transfer status failed: {code}: {self.last_error()}")
        text = buf.value.decode("utf-8", "replace")
        try:
            return json.loads(text) if text else {}
        except ValueError:
            raise RuntimeError(f"transfer status 返回非法 JSON: {text!r}") from None

    def destroy(self, handle) -> int:
        """Destroy the handle (single-shot semantics; if running, cancel first and join with a 3s timeout); remove callback references synchronously."""
        ret = self._lib.mspeech_transfer_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def notify_device_action(self, handle, addr, action, value) -> int:
        """Forward a device action (dm `ACTION_SET_FTP_TRANSFER`=0x9C; wakes up when value=1 and addr matches).

        `addr` None → NULL (library returns -13).
        """
        addr_bytes = None if addr is None else _utf8(addr, "addr")
        return self._lib.mspeech_transfer_notify_device_action(
            handle, addr_bytes, action, value)

    def notify_device_action_correlated(self, handle, addr, action, value,
                                        command_id: int) -> int:
        """Device action forwarding with command_id (0x9C + command_id, preventing late replies from being mismatched)."""
        addr_bytes = None if addr is None else _utf8(addr, "addr")
        return self._lib.mspeech_transfer_notify_device_action_correlated(
            handle, addr_bytes, action, value, int(command_id))

    @contextlib.contextmanager
    def session(self, callback, dm_handle=None, user=None):
        """Handle lifecycle context manager: enter creates, exit destroys."""
        handle = self.create(callback, dm_handle, user)
        try:
            yield handle
        finally:
            self.destroy(handle)

    def callback_count(self) -> int:
        return len(self._callbacks)


# ---- MAC conversion (semantics match mspeech_utils.py in the reference implementation) ----

def mac_little(mac: str) -> str:
    """Swap MAC string bytes pairwise; equivalent to `get_mac_little`."""
    if len(mac) % 2 or not mac.isascii():
        return mac
    return "".join(mac[i - 1:i + 1] for i in range(len(mac) - 1, 0, -2))


def mac_str_to_bytes(mac: str) -> bytes:
    """`mac` from snapshot/scan JSON (of the form `aa:bb:cc:dd:ee:ff`) → the 6 bytes required for connect/remove."""
    compact = mac.replace(":", "").replace("-", "").strip()
    if len(compact) != 12:
        raise ValueError(f"invalid mac: {mac!r}")
    return bytes.fromhex(mac_little(compact))


def bytes_to_mac_str(data) -> str:
    """6 bytes little-endian → a `get_mac_str`-style 12-digit hex string."""
    b = bytes(data)
    return "".join(f"{b[i]:02x}" for i in (5, 4, 3, 2, 1, 0))


# ---- Shared pure-function source of truth (readiness check / translation stitching) ----

def device_ready_keys(snapshot: dict) -> list[str]:
    """Ready device keys: entries in the snapshot that contain product_no+mac (aligned with the readiness check in the voice flow)."""
    if not isinstance(snapshot, dict):
        return []
    return sorted(
        key for key, snap in snapshot.items()
        if isinstance(snap, dict) and snap.get("product_no") and snap.get("mac"))


def join_translation(payload: dict) -> str:
    """Concatenation of `dst[].translate_text` from the translate_mt response (aligned with the translation rendering on the voice page)."""
    if not isinstance(payload, dict):
        return ""
    dst = payload.get("dst") or []
    if not isinstance(dst, list):
        return ""
    return "".join(str(item.get("translate_text") or "")
                   for item in dst if isinstance(item, dict))
