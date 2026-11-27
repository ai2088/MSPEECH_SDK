# -*- encoding: utf-8 -*-
"""mspeech-transfer C ABI bindings (fast device recording transfer: WiFi FTP hotspot / wired MD-REC direct copy).

Capability interfaces (15 symbols, ABI 2): handle lifecycle `create/start/cancel/status/destroy` +
device action forwarding `notify_device_action`, `capability`, `notify_device_disconnected`,
0x9D `query_unsynced_count/notify_unsynced_count`, metadata
`mark_deleted_local/synced_names/is_synced`; all capability interfaces return -26 on non-macOS/Windows.

Callback contract: `MspeechTransferEventCallback(json, user)`; `json` is a `c_char_p` of UTF-8 JSON text,
the pointer is valid only during this callback, and the caller must dereference it inside the callback
(e.g. `json.loads`) and keep its own copy. Events are raised on the library-internal `mspeech-transfer`
worker thread; the only exception is that start's three kinds of error events — busy (-28) / detached (-30) /
wifi missing dm (-13) — are dispatched synchronously on the **calling thread**.
Callbacks should return quickly; calling cancel / destroy inside a callback is **forbidden**.

Event JSON schema (ABI 2, legacy fields retained):
- state     `{"action":"transfer","event":"state","status":"ftp_enabling|
             connecting_wifi|connected_wifi|connecting_ftp|syncing|completed|
             error|cancelled|done","phase":"…","progress":0-100,"percent":f64,
             "message":"…","current_file":"…","total":N,"total_files":N,
             "synced":N,"synced_files":N,"error_code":"…","error_detail":"…",
             "failed_files":["…"],"bytes_done":N,"bytes_total":N}`
- file      `{"action":"transfer","event":"file","name":"x.opus","index":1,
             "total":N,"ok":true,"error":"","error_code":"…","size":N,
             "bytes_done":N,"output_path":"…","wav_name":"x.wav"}`
- completed `{"action":"transfer","event":"completed","synced":N,"total":N,
             "failed":["…"],"failed_files":[{"name","error_code","error"}],
             "failed_count":N,"unsynced_count":N,"outcome":"completed|partial|failed"}`
- error     `{"action":"transfer","event":"error","code":-33,
             "error_code":"WIFI_CONNECT_FAILED","detail":"…"}`
- cancelled `{"action":"transfer","event":"cancelled","synced":N,"total":N}`

start's config is a dict or JSON text (dict goes through json.dumps, None → NULL yields -13 from the library side):
`{"mode":"wifi|wired",      // default wifi;
  "addr"/"device_addr":"…", // required for wifi: device address (dm session key);
  "download_dir":"…",       // default $HOME/<channel dir>/OfflineRecordFiles
  "source_path":"…",        // required for wired: MD-REC mount directory (must exist and be a directory)
  "remote_dir":"…",         // default /RECORDS
  "filter_extension":"…",   // default .opus
  "hardware_ip"/"ftp_port"/"ftp_user"/"ftp_password":"…", // defaults 192.168.0.1/21/FTPX/12345678
  "resume":true,"resume_path":"…","metadata_path":"…",
  "timestamp_local":true,"wired_source_mode":"records|root",
  "ftp_list_mode":"cwd|path","ftp_session_mode":"per_task|per_operation",
  "ftp_connect_timeout_ms":30000,"ftp_ack_timeout_ms":15000,
  "ip_poll_timeout_ms":10000,"file_throttle_ms":1000,
  "remove_profile_on_disconnect":false}`
Invalid JSON / missing required fields → -13 (**task is not started**, no side effects).
wifi mode requires a dm handle to be passed at create time (None → NULL means start → -13);
wired mode does not touch the device, so the dm handle may be None.

Return values are uniformly int32 error codes (the set actually used by this library):
- 0 success; -13 invalid argument (NULL handle/callback/output buffer, invalid config JSON, wifi missing addr,
  wifi start where create was not given a dm handle); -21 invalid state (cancel while Idle);
- -25 output buffer too small (status; zero bytes written); -26 platform not supported (non macOS/Windows);
- -28 busy (repeated start while a task is already running); -30 system/network/FTP failure (including detached handle);
- -33 permission/hotspot connection failure (WiFi association / FTP enabling); -99 FFI boundary panic fallback.

Convenience layer error semantics: `create` failure raises RuntimeError; `status()` failure raises
RuntimeError (`-25` retries with a doubled buffer, pattern aligned with ocr `_sync_json`);
`start` / `cancel` / `notify_device_action` / `destroy` return the raw error code;
the context manager `session(callback, dm_handle=None)` enters create and exits destroy.
"""
import contextlib
import ctypes as c
import json
import subprocess
import sys

from ._loader import load_library, platform_dir, platform_os

# Transfer event callback (UTF-8 JSON + NUL; the pointer is valid only during this callback).
MspeechTransferEventCallback = c.CFUNCTYPE(None, c.c_char_p, c.c_void_p)
P = c.c_void_p

# All 15 exports (ABI 2): name -> argtypes (see RESTYPES for restype).
ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "create": [P, MspeechTransferEventCallback, P, c.POINTER(c.c_void_p)],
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

# All exports uniformly return int32 error codes.
RESTYPES = {name: c.c_int32 for name in ARGTYPES}

# status JSON output buffer: starts at 1KB; on -25 (buffer too small, zero bytes written) retries with a doubled buffer, capped at 64KB
# (state snapshots are only a few hundred bytes; the endpoint still aligns with ocr's retry pattern for the -25 zero-write semantics).
_OUT_INITIAL = 1024
_OUT_MAX = 64 * 1024
_BUFFER_TOO_SMALL = -25


def _config_bytes(config, name: str = "config"):
    """start config → config_json bytes; None → None (-13 from the library side).

    - dict → JSON (ensure_ascii=False); str → raw JSON text (validity checked by the library side);
    - None → None (NULL, -13 from the library side); other types raise TypeError.
    """
    if config is None:
        return None
    if isinstance(config, str):
        return config.encode("utf-8")
    if isinstance(config, dict):
        return json.dumps(config, ensure_ascii=False).encode("utf-8")
    raise TypeError(f"{name} must be dict or str, got {type(config).__name__}")


def _text_or_none(value, name: str):
    """str/bytes → UTF-8 bytes; None → None (NULL); other types raise TypeError."""
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8")
    raise TypeError(f"{name} must be str or None, got {type(value).__name__}")


def _exported_symbols(path: str):
    """Enumerate the `mspeech_transfer_*` export names in the library; returns None when nm/dumpbin is unavailable."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["nm", "-gU", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1].lstrip("_")
                    for line in out.splitlines() if "mspeech_transfer_" in line}
        if sys.platform.startswith("linux"):
            out = subprocess.run(["nm", "-D", "--defined-only", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_transfer_" in line}
        if sys.platform.startswith("win"):
            out = subprocess.run(["dumpbin", "/exports", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_transfer_" in line}
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class TransferLib:
    """Load the library + bind argtypes + hold event callback references per handle to prevent GC.

    The handle returned by `create` is a `c_void_p`; event callback ownership is held per handle,
    and the Python side must not release it early (the reference is removed synchronously on destroy; destroy is single-shot).
    """

    def __init__(self, path=None):
        self._callbacks = {}
        name = {
            "macos": "libmspeech_transfer.dylib",
            "linux": "libmspeech_transfer.so",
        }.get(platform_os(), "mspeech_transfer.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"] if path is None else [path])
        self._bind()

    def _bind(self):
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_transfer_{name}")
            fn.argtypes = argtypes
            fn.restype = RESTYPES[name]

    def assert_argtypes_cover(self) -> None:
        """Verify that the library's exported symbol set exactly matches ARGTYPES; raise AssertionError on any mismatch."""
        exported = _exported_symbols(self._lib._name)
        covered = {f"mspeech_transfer_{name}" for name in ARGTYPES}
        if exported is None:
            missing = [name for name in covered if not hasattr(self._lib, name)]
            assert not missing, f"library missing exports for ARGTYPES: {sorted(missing)}"
            return
        missing = sorted(exported - covered)
        extra = sorted(covered - exported)
        assert not missing, f"ARGTYPES missing library exports: {missing}"
        assert not extra, f"ARGTYPES declares absent library exports: {extra}"

    def abi_version(self) -> int:
        return self._lib.mspeech_transfer_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_transfer_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def create(self, callback=None, dm_handle=None, user=None):
        """Create a transfer handle (pure in-memory operation, does not start a transfer); returns the handle.

        `callback` is required (None is equivalent to a NULL callback, constructed as a null pointer with no args, and the library side returns -13);
        `dm_handle` is the host's device-manager handle (`c_void_p`; may be None → NULL;
        with NULL, wired mode is available and wifi mode start returns -13); `user` is passed through as `c_void_p`
        to the callback's second argument. Callback ownership is held per handle and must not be released before destroy.
        """
        cb = MspeechTransferEventCallback() if callback is None \
            else MspeechTransferEventCallback(callback)
        handle = c.c_void_p()
        ret = self._lib.mspeech_transfer_create(dm_handle, cb, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"transfer create failed: {ret}: {self.last_error()}")
        # Callback ownership is held per handle: the Rust side stores the raw function pointer, and the Python side must not release it early.
        self._callbacks[handle.value] = cb
        return handle

    def start(self, handle, config) -> int:
        """Start a transfer (asynchronous worker; progress via event callbacks); returns an error code.

        `config` is a dict / JSON text (shape see the module docs); failure paths (-13 invalid config,
        -28 busy, -30 detached, -13 wifi missing dm) do not start a task. **Do not call from inside a callback**.
        """
        return self._lib.mspeech_transfer_start(handle, _config_bytes(config))

    def continue_transfer(self, handle, files=None) -> int:
        return self._lib.mspeech_transfer_continue(handle, json.dumps(files).encode("utf-8"))

    def cancel(self, handle) -> int:
        """Cooperatively cancel the current task; returns -21 when Idle (no running task). **Do not call from inside a callback**."""
        return self._lib.mspeech_transfer_cancel(handle)

    def status(self, handle) -> dict:
        """Query the current task snapshot; returns `{}` when there is no task; raises RuntimeError on failure.

        Fields: `{"status","progress","message","current_file","total","synced"}`;
        on `-25` (buffer too small, zero bytes written) retries with a doubled buffer up to 64KB.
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

    def capability(self) -> dict:
        """Device fast-transfer capability `{"has_wifi": bool, "interface": str|None}`."""
        return self._json_output(
            lambda buf, size: self._lib.mspeech_transfer_capability(buf, size),
            "capability")

    def _json_output(self, call, name: str):
        size = _OUT_INITIAL
        while True:
            buf = c.create_string_buffer(size)
            code = call(buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
            if size >= _OUT_MAX:
                raise RuntimeError(
                    f"mspeech_transfer_{name} 输出超过 {size} 字节: {self.last_error()}")
            size = min(size * 2, _OUT_MAX)
        if code != 0:
            raise RuntimeError(
                f"mspeech_transfer_{name} failed: {code}: {self.last_error()}")
        text = buf.value.decode("utf-8", "replace")
        try:
            return json.loads(text) if text else {}
        except ValueError:
            raise RuntimeError(
                f"mspeech_transfer_{name} 返回非法 JSON: {text!r}") from None

    def notify_device_disconnected(self, handle, addr) -> int:
        """Device offline/hot-plug: aborts the 0x9C wait whose addr matches and settles with FTP_ENABLE_FAILED."""
        return self._lib.mspeech_transfer_notify_device_disconnected(
            handle, _text_or_none(addr, "addr"))

    def query_unsynced_count(self, handle, addr, timeout_ms: int = 10000) -> int:
        """Query the device's unsynced file count (0x9D); returns 0 on timeout."""
        out = c.c_int64(0)
        ret = self._lib.mspeech_transfer_query_unsynced_count(
            handle, _text_or_none(addr, "addr"), int(timeout_ms), c.byref(out))
        if ret != 0:
            raise RuntimeError(
                f"transfer query_unsynced_count failed: {ret}: {self.last_error()}")
        return out.value

    def notify_unsynced_count(self, handle, addr, count: int) -> int:
        """Forward the 0x9D receipt (wakes up the query_unsynced_count waiter)."""
        return self._lib.mspeech_transfer_notify_unsynced_count(
            handle, _text_or_none(addr, "addr"), int(count))

    def mark_deleted_local(self, handle, wav_name) -> dict:
        """UI deletes a local WAV: removes the files record and adds it to pending_deletes; on a hit, returns the device/opus name."""
        return self._json_output(
            lambda buf, size: self._lib.mspeech_transfer_mark_deleted_local(
                handle, _text_or_none(wav_name, "wav_name"), buf, size),
            "mark_deleted_local")

    def synced_names(self, handle) -> list:
        """Synced WAV names for all devices (sorted array)."""
        return self._json_output(
            lambda buf, size: self._lib.mspeech_transfer_synced_names(handle, buf, size),
            "synced_names")

    def is_synced(self, handle, addr, wav_name) -> bool:
        """Whether the specified device has recorded a given WAV."""
        out = c.c_int32(0)
        ret = self._lib.mspeech_transfer_is_synced(
            handle, _text_or_none(addr, "addr"),
            _text_or_none(wav_name, "wav_name"), c.byref(out))
        if ret != 0:
            raise RuntimeError(
                f"transfer is_synced failed: {ret}: {self.last_error()}")
        return bool(out.value)

    def destroy(self, handle) -> int:
        # Note: destroy still returns 0 when the worker join times out (detached), and callbacks are not guaranteed to have stopped afterwards;
        # if the host observes extremely late events, it should ignore them itself.
        """Destroy the handle (single-shot semantics; if running, cancel first and join with a 3s time limit); removes the callback reference synchronously."""
        ret = self._lib.mspeech_transfer_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def notify_device_action(self, handle, addr, action, value) -> int:
        """Forward a device action (called when UIdemo receives dm `ACTION_SET_FTP_TRANSFER`=0x9C).

        action==0x9C and value==1 and addr matches the current task → wakes up the hotspot-ready wait;
        other combinations are ignored and return 0; `addr` is None → NULL (-13 from the library side).
        """
        return self._lib.mspeech_transfer_notify_device_action(
            handle, _text_or_none(addr, "addr"), action, value)

    def notify_device_action_correlated(self, handle, addr, action, value,
                                        command_id: int) -> int:
        """Action forwarding with command_id (0x9C + command_id), avoiding cross-talk with late receipts."""
        return self._lib.mspeech_transfer_notify_device_action_correlated(
            handle, _text_or_none(addr, "addr"), action, value, int(command_id))

    @contextlib.contextmanager
    def session(self, callback, dm_handle=None, user=None):
        """Handle lifecycle context manager: enters create, exits destroy.

        Usage: `with transfer.session(on_event, dm_handle) as handle:
        transfer.start(handle, cfg)`.
        """
        handle = self.create(callback, dm_handle, user)
        try:
            yield handle
        finally:
            self.destroy(handle)

    def callback_count(self) -> int:
        return len(self._callbacks)
