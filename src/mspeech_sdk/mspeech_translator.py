# -*- encoding: utf-8 -*-
"""mspeech-translator C ABI bindings (detect / translate_mt / at; unified JSON event callback).

Callback convention: `callback(event_type, json, user)`; `json` is a `c_char_p` of
UTF-8 JSON text, the pointer is valid only during this callback, and the caller must
dereference it inside the callback (e.g. `json.loads`) and then save the result itself;
json is always JSON text (`{}` when there is no payload) and is never None.

Event JSON schema (for event_type see the EVENT_* constants; field-by-field compatible
with the Python event dicts):
- LOG(0)      {"action":"log","level":"DEBUG|INFO|WARNING|ERROR","data":"..."}
- ENTRY(1)    {"action":"entry","data":{"original_index":N,"original_text":"...",
                "translate_text":"...","status":N,"index":N,"tokens":N}}
- COMPLETE(2) {"action":"complete","data":{"dst":[{"original_position":N,
                "translate_position":N,"original_index":N,"original_text":"...",
                "translate_text":"..."}],"tokens":N}}
- ERROR(3)    {"action":"error","data":"..."}

Synchronous interface call constraints: `detect`/`translate_mt` block on the calling
thread (remote timeout: detect 30s / mt 300s) — do not call them inside an event
callback (this blocks the dispatch thread, stalling subsequent events and destroy), and
do not call them inside an async runtime context (Rust-side `block_on` panics → -99);
call them on a dedicated worker thread.

AT threading model: after `at_create`, the handle internally owns the control task and
the dispatch thread; `at_start` returns asynchronously and reports results via the
callback; `at_cancel` returns immediately; `at_destroy` may be called from inside a
callback (internally it defers the join to avoid self-deadlock).
"""
import ctypes as c
import json
import subprocess
import sys

from ._loader import load_library, platform_dir, platform_os

TR_CB = c.CFUNCTYPE(None, c.c_int32, c.c_char_p, c.c_void_p)
P = c.c_void_p

# Event types (matching the Rust TrEventKind discriminant values)
EVENT_LOG, EVENT_ENTRY, EVENT_COMPLETE, EVENT_ERROR = range(4)

# Synchronous interface output buffer: initial size estimated from the input (see _estimate_out_size),
# on -25 (insufficient buffer) retry with double the size, up to a 1MB limit.
_OUT_INITIAL = 64 * 1024
_OUT_MAX = 1024 * 1024
_BUFFER_TOO_SMALL = -25

# All 10 exports: name -> argtypes (see RESTYPES for restype; symbol prefix mspeech_tr_).
ARGTYPES = {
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

# All exports uniformly return an int32 error code.
RESTYPES = {name: c.c_int32 for name in ARGTYPES}


def _utf8(value, name: str) -> bytes:
    """Strictly encode to a UTF-8 byte string (raises TypeError for non-str, avoiding None silently becoming b"None")."""
    if not isinstance(value, str):
        raise TypeError(f"{name} must be str, got {type(value).__name__}")
    return value.encode("utf-8")


def _estimate_out_size(text_bytes: bytes) -> int:
    """Estimate the output buffer from the input bytes: max(64KB, input*4 + 4096) (headroom for JSON escaping expansion)."""
    return max(_OUT_INITIAL, len(text_bytes) * 4 + 4096)


def _exported_symbols(path: str):
    """Enumerate the `mspeech_tr_*` export names in the library; returns None when nm/dumpbin is unavailable."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["nm", "-gU", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1].lstrip("_")
                    for line in out.splitlines() if "mspeech_tr_" in line}
        if sys.platform.startswith("linux"):
            out = subprocess.run(["nm", "-D", "--defined-only", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_tr_" in line}
        if sys.platform.startswith("win"):
            out = subprocess.run(["dumpbin", "/exports", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_tr_" in line}
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class TranslatorLib:
    """Load the library + bind argtypes + hold the callback reference per handle to prevent GC.

    The handle returned by `at_create` is a `c_void_p`; callback ownership is held per
    handle, and the reference is removed synchronously on destroy (at_destroy may be
    called from inside a callback; the Rust side reclaims the handle lazily, and after
    this method returns the handle no longer triggers callbacks).
    """

    def __init__(self, path=None):
        self._callbacks = {}
        name = {
            "macos": "libmspeech_translator.dylib",
            "linux": "libmspeech_translator.so",
        }.get(platform_os(), "mspeech_translator.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"] if path is None else [path])
        self._bind()

    def _bind(self):
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_tr_{name}")
            fn.argtypes = argtypes
            fn.restype = RESTYPES[name]

    def assert_argtypes_cover(self) -> None:
        """Verify that the library's exported symbol set exactly matches ARGTYPES; raises AssertionError on mismatch."""
        exported = _exported_symbols(self._lib._name)
        covered = {f"mspeech_tr_{name}" for name in ARGTYPES}
        if exported is None:
            missing = [name for name in covered if not hasattr(self._lib, name)]
            assert not missing, f"library missing exports for ARGTYPES: {sorted(missing)}"
            return
        missing = sorted(exported - covered)
        extra = sorted(covered - exported)
        assert not missing, f"ARGTYPES missing library exports: {missing}"
        assert not extra, f"ARGTYPES declares absent library exports: {extra}"

    def abi_version(self) -> int:
        return self._lib.mspeech_tr_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_tr_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def _sync_json(self, name: str, *args, initial=None):
        """Call a synchronous JSON-output interface; returns `(code, dict)`.

        The output buffer starts from an estimate based on the input (max(64KB, input bytes*4+4096));
        on `-25` (insufficient buffer) retry with double the size up to 1MB, and if still insufficient
        raise RuntimeError with last_error attached; on `-30` (cloud
        failure) / `-31` (missing auth) the Rust side still writes fallback JSON, which is parsed and returned as usual.
        """
        fn = getattr(self._lib, f"mspeech_tr_{name}")
        size = _OUT_INITIAL if initial is None else initial
        while True:
            buf = c.create_string_buffer(size)
            code = fn(*args, buf, size)
            if code != _BUFFER_TOO_SMALL:
                break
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

    def detect(self, text: str, fallback_lang: str):
        """Language detection (synchronous blocking); returns `(code, dict)`.

        code 0 means success; -30 cloud failure / -31 missing auth, in which case dict is the fallback structure
        `{"lang":fallback_lang,"name":mapped name or "auto-detect","candidates":[]}`.
        """
        text_bytes = _utf8(text, "text")
        return self._sync_json(
            "detect", text_bytes, _utf8(fallback_lang, "fallback_lang"),
            initial=_estimate_out_size(text_bytes))

    def translate_mt(self, text: str, t_from: str, t_to: str):
        """Machine translation (synchronous blocking, segments internally); returns `(code, dict)`.

        code 0 means success; on -30/-31, dict is the fallback
        `{"dst":[],"translate_whole":"translate error"}`.
        """
        text_bytes = _utf8(text, "text")
        return self._sync_json(
            "translate_mt",
            text_bytes,
            _utf8(t_from, "t_from"),
            _utf8(t_to, "t_to"),
            initial=_estimate_out_size(text_bytes),
        )

    def at_create(self, callback):
        """Create an AI translation handle; callback signature is `fn(event_type, json, user)`; returns the handle."""
        cb = TR_CB(callback)
        handle = c.c_void_p()
        ret = self._lib.mspeech_tr_at_create(cb, None, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"at create failed: {ret}: {self.last_error()}")
        self._callbacks[handle.value] = cb
        return handle

    def at_start(self, handle, text: str, t_from=None, t_to=None) -> int:
        """Start AI translation asynchronously (returns immediately after completing auth internally).

        When `t_from`/`t_to` are None, the engine defaults are used ("Chinese"/"English"); calling
        start again while running returns -28; auth failure returns -31 and reports an ERROR event asynchronously.
        """
        return self._lib.mspeech_tr_at_start(
            handle,
            _utf8(text, "text"),
            None if t_from is None else _utf8(t_from, "t_from"),
            None if t_to is None else _utf8(t_to, "t_to"),
        )

    def at_cancel(self, handle) -> int:
        """Cancel translation (returns immediately); returns -21 when not running."""
        return self._lib.mspeech_tr_at_cancel(handle)

    def at_destroy(self, handle) -> int:
        """Release the handle (single call); may be called from inside a callback.

        When called from inside a callback, this method may execute on the dispatch thread's stack: the Rust-side destroy first sets the callback stop
        signal and defers the join, so after it returns the handle no longer triggers callbacks; the Python-side callback reference is removed here.
        """
        ret = self._lib.mspeech_tr_at_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def callback_count(self) -> int:
        return len(self._callbacks)
