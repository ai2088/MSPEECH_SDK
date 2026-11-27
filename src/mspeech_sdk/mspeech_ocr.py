# -*- encoding: utf-8 -*-
"""mspeech-ocr C ABI bindings (three synchronous interfaces: general / chat_ocr / Tencent table, plus the document OCR handle).

Callback contract: `callback(kind, json, user)`; `json` is a `c_char_p` of UTF-8 JSON text, and the pointer is valid only during this callback — the caller must dereference it inside the callback (e.g. `json.loads`) and save the result itself; `json` is always JSON text (`{}` when there is no payload) and is never None.

Event JSON schema (for kind see the OCR_EVENT_* constants, matching the implementation's discriminant values):
- LOG(0)      {"action":"log","level":"debug|info|warning|error","data":"..."}
- PAGE(1)     {"action":"page","data":{"page":N(starting from 1),"total":N,
                "items":[{"text":"...","ref":"...","rect":[...]}]}} (emitted at page-stream EOF)
- COMPLETE(2) {"action":"complete","data":{"pages":N}} (success path only; not emitted on cancel)
- ERROR(3)    {"action":"error","data":"...","code":N} (auth -29/-31 / cancel -21 /
                overall timeout -12 / parameter -13 / cloud failure -30)

Synchronous interfaces (`general`/`translate`/`table`) failure path is **zero-write** (the out buffer keeps its original value, payload returns `{}`) — an intentional divergence from the translator bindings' fallback JSON semantics (translator still writes fallback JSON on -30/-31); the only failure code that needs a retry is `-25` (insufficient buffer, likewise zero-write, retried with a doubled buffer). Synchronous interfaces block on the calling thread (general 20s / translate 120s / table 30s) — do not call them inside event callbacks (this blocks the dispatch thread, stalling subsequent events and destroy), nor inside an async runtime context (Rust-side `block_on` panic → -99); call them from a dedicated worker thread and allow for the timeout.

document threading model: after `document_create`, a control task and a dispatch thread are held internally; `start` returns asynchronously and results are reported via PAGE/COMPLETE/ERROR events; `cancel` returns immediately (-21 when Idle; while running, the result is concluded asynchronously with ERROR(code=-21)); `destroy` is a **single call** (not idempotent, the handle must not be reused; may be called from within a callback, with an internal delayed join to prevent self-deadlock), and after it returns the handle no longer triggers callbacks.
"""
import ctypes as c
import json
import subprocess
import sys

from ._loader import load_library, platform_dir, platform_os

OCR_CB = c.CFUNCTYPE(None, c.c_int32, c.c_char_p, c.c_void_p)
P = c.c_void_p

# Event types (matching the Rust OcrEventKind discriminant values)
OCR_EVENT_LOG, OCR_EVENT_PAGE, OCR_EVENT_COMPLETE, OCR_EVENT_ERROR = range(4)

# All 10 exports: name -> argtypes (restype see RESTYPES; symbol prefix mspeech_ocr_).
ARGTYPES = {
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

# All exports uniformly return an int32 error code.
RESTYPES = {name: c.c_int32 for name in ARGTYPES}

# Synchronous interface output buffer retry: lower bound _OUT_INITIAL 64KB (starting point scaled by input, see
# _estimate_out_size), retry with doubling on -25 (insufficient buffer), upper bound _OUT_MAX 4MB
# (aligned with src/sdk_loader.py; the table excel_base64 may be large, and 1MB would trigger a full-round resend).
_OUT_INITIAL = 64 * 1024
_OUT_MAX = 4 * 1024 * 1024
_BUFFER_TOO_SMALL = -25


def _json_bytes(value, name: str) -> bytes:
    """dict → UTF-8 JSON (ensure_ascii=False); str → UTF-8; anything else raises TypeError."""
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False).encode("utf-8")
    raise TypeError(f"{name} must be dict or str, got {type(value).__name__}")


def _estimate_out_size(request_bytes: bytes) -> int:
    """Estimate the output buffer from the input bytes: max(64KB, input*4 + 4096) (headroom for JSON escaping expansion).

    A -25 retry resends the entire request once (over the network), so the starting point is scaled by the input to reduce retries.
    """
    return max(_OUT_INITIAL, len(request_bytes) * 4 + 4096)


def _exported_symbols(path: str):
    """Enumerate the `mspeech_ocr_*` export names in the library; returns None when nm/dumpbin is unavailable."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["nm", "-gU", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1].lstrip("_")
                    for line in out.splitlines() if "mspeech_ocr_" in line}
        if sys.platform.startswith("linux"):
            out = subprocess.run(["nm", "-D", "--defined-only", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_ocr_" in line}
        if sys.platform.startswith("win"):
            out = subprocess.run(["dumpbin", "/exports", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_ocr_" in line}
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class OcrLib:
    """Load the library + bind argtypes + hold callback references per handle to prevent GC.

    The handle returned by `document_create` is a `c_void_p`; callback ownership is held per handle,
    and the reference is removed synchronously on destroy (document_destroy may be called from within a callback; the Rust side reclaims lazily,
    and after this method returns the handle no longer triggers callbacks). destroy is a single call (not idempotent).
    """

    def __init__(self, path=None):
        self._callbacks = {}
        name = {
            "macos": "libmspeech_ocr.dylib",
            "linux": "libmspeech_ocr.so",
        }.get(platform_os(), "mspeech_ocr.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"] if path is None else [path])
        self._bind()

    def _bind(self):
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_ocr_{name}")
            fn.argtypes = argtypes
            fn.restype = RESTYPES[name]

    def assert_argtypes_cover(self) -> None:
        """Verify that the library's exported symbol set exactly matches ARGTYPES; raise AssertionError on any mismatch."""
        exported = _exported_symbols(self._lib._name)
        covered = {f"mspeech_ocr_{name}" for name in ARGTYPES}
        if exported is None:
            missing = [name for name in covered if not hasattr(self._lib, name)]
            assert not missing, f"library missing exports for ARGTYPES: {sorted(missing)}"
            return
        missing = sorted(exported - covered)
        extra = sorted(covered - exported)
        assert not missing, f"ARGTYPES missing library exports: {missing}"
        assert not extra, f"ARGTYPES declares absent library exports: {extra}"

    def abi_version(self) -> int:
        return self._lib.mspeech_ocr_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_ocr_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def _sync_json(self, name: str, request):
        """Call a synchronous JSON-output interface; returns `(code, dict)`.

        The output buffer starts from an estimate based on the input (max(64KB, input*4+4096)); on `-25` (insufficient buffer)
        it retries with doubling up to 4MB; the failure path (-13/-29/-30/-31/-12/-99) is **zero-write** —
        `payload` is `{}`, and the caller determines the error from `code` and reads `last_error()` (different from
        the translator bindings' fallback JSON semantics).
        """
        request_bytes = _json_bytes(request, "request")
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
        """General OCR (synchronous blocking, 20s timeout); returns `(code, dict)`.

        request is a dict/JSON text: `{"image_base64"|"image_path","format"?}`;
        on success the dict looks like `{"text":"...","paragraphs":[{"text":"...","rect":[...]}]}`
        (rect is None for paragraphs without coordinates).
        """
        return self._sync_json("general", request)

    def translate(self, request):
        """chat_ocr recognition + translation (synchronous blocking; images processed serially one at a time, 120s per image); returns `(code, dict)`.

        request: `{"images":[{"image_base64"|"image_path"}...],"format"?,
        "t_from"?="auto","t_to"?="cn"}`; on success the dict looks like
        `{"items":[{"text":...,"translate":...,"ref":...,"rect":...}]}`
        (text/translate may be a string or a two-dimensional array).
        """
        return self._sync_json("translate", request)

    def table(self, request):
        """Table OCR (synchronous blocking, 30s; no device auth context required); returns `(code, dict)`.

        request: `{"image_base64"|"image_path"}`; on success the dict looks like
        `{"cells":[...],"excel_base64":"...","request_id":"..."}`.
        """
        return self._sync_json("table", request)

    def document_create(self, callback, user=None):
        """Create a document OCR handle; callback signature `fn(kind, json, user)`; returns a handle.

        `callback` is required (None raises TypeError when constructing the callback type); `user` is passed through
        as `c_void_p` to the callback's third argument; callback ownership is held per handle, and this object's reference must not be
        released early before destroy.
        """
        cb = OCR_CB(callback)
        handle = c.c_void_p()
        ret = self._lib.mspeech_ocr_document_create(cb, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"ocr document create failed: {ret}: {self.last_error()}")
        self._callbacks[handle.value] = cb
        return handle

    def document_start(self, handle, request) -> int:
        """Start document OCR asynchronously (returns immediately after internal auth completes; results are reported via events).

        Calling start again while running returns -28; auth failure returns -31 and asynchronously reports an ERROR event,
        and the handle remains retryable. request: `{"images":[...],"format"?}`.
        """
        return self._lib.mspeech_ocr_document_start(handle, _json_bytes(request, "request"))

    def document_cancel(self, handle) -> int:
        """Cancel document OCR (returns immediately; returns -21 when Idle and not running).

        While running, the cancel result is concluded asynchronously with an ERROR(code=-21) event (no COMPLETE is sent).
        """
        return self._lib.mspeech_ocr_document_cancel(handle)

    def document_destroy(self, handle) -> int:
        """Release the handle (**single call**, not idempotent; may be called from within a callback).

        When called from within a callback, this method may execute on the dispatch thread's stack: the Rust-side destroy first sets the callback stop
        signal and delays the join, and after it returns the handle no longer triggers callbacks; here the Python-side callback reference is removed.
        """
        ret = self._lib.mspeech_ocr_document_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def callback_count(self) -> int:
        return len(self._callbacks)
