# -*- encoding: utf-8 -*-
"""mspeech-clipboard C ABI bindings (multi-format clipboard read/write / backup and restore / text delivery).

Capability interfaces: text and PNG / RGBA image writes, verified text writes, text reads (zero-write `-25`
semantics), backup / restore (legacy thread-local interface + new cross-thread handle interface), clear, change count, and text delivery
(`mode_json` option).

Threading model: apart from the legacy `backup` / `restore`, all interfaces can be called from any thread; the legacy interfaces use library-internal
**thread-local** backup state and must be called in pairs on the same thread. The new handle interfaces `backup_create` /
`restore_backup` / `backup_destroy` keep the backup in a library worker thread; handles can cross threads,
restore may be called repeatedly, and destroy must be called exactly once.

Return values are uniformly int32 error codes (the set actually used by this library):
- 0 success;
- -13 invalid argument (NULL / invalid UTF-8 / invalid mode_json / negative length / invalid image size or mask);
- -20 invalid handle (backup handle is NULL);
- -25 output buffer too small (includes trailing NUL; no bytes are written);
- -26 unsupported platform (all capability interfaces short-circuit on non-macOS/Windows, message is readable);
- -30 system call failed / write verification timed out / delivery pipeline failed;
- -99 FFI boundary panic fallback.

Convenience-layer error semantics: `read_text()` / `backup_create()` raise RuntimeError on failure (message contains
the error code and `last_error()`); the remaining write/restore interfaces return the raw error code, and callers read
`last_error()` as needed.

`deliver_text` is a synchronous blocking call that dispatches synthetic key presses via the main thread: the host must periodically pump the main
run loop (otherwise main-thread dispatch times out with -30); synthetic key presses depend on accessibility permission, and when not granted the system
may silently drop the keys (still returning 0) — the host should guide the user to grant permission.
"""
import ctypes as c
import json
import subprocess
import sys

from ._loader import load_library, platform_dir, platform_os

# All 15 exports: name -> argtypes (see RESTYPES for restype; symbol prefix mspeech_clipboard_).
ARGTYPES = {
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

# Image format bits (0 = all).
IMAGE_FORMAT_PNG = 0x1
IMAGE_FORMAT_CF_DIB = 0x2
IMAGE_FORMAT_CF_BITMAP = 0x4

# All exports uniformly return int32 error codes.
RESTYPES = {name: c.c_int32 for name in ARGTYPES}

# Read-text output buffer: starts at 64KB, doubles and retries on -25 (buffer too small, zero writes), capped at 4MB.
_OUT_INITIAL = 64 * 1024
_OUT_MAX = 4 * 1024 * 1024
_BUFFER_TOO_SMALL = -25


def _utf8(value, name: str) -> bytes:
    """Strictly encode to a UTF-8 byte string (non-str raises TypeError, avoiding None silently becoming b"None")."""
    if not isinstance(value, str):
        raise TypeError(f"{name} must be str, got {type(value).__name__}")
    return value.encode("utf-8")


def _json_bytes(value, name: str):
    """dict → UTF-8 JSON; str → UTF-8; None → None (left to the library-side default/NULL)."""
    if value is None:
        return None
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False).encode("utf-8")
    raise TypeError(f"{name} must be dict or str, got {type(value).__name__}")


def _exported_symbols(path: str):
    """Enumerate the `mspeech_clipboard_*` export names in the library; returns None when nm/dumpbin is unavailable."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["nm", "-gU", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1].lstrip("_")
                    for line in out.splitlines() if "mspeech_clipboard_" in line}
        if sys.platform.startswith("linux"):
            out = subprocess.run(["nm", "-D", "--defined-only", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_clipboard_" in line}
        if sys.platform.startswith("win"):
            out = subprocess.run(["dumpbin", "/exports", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_clipboard_" in line}
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class ClipboardLib:
    """Load the library and bind argtypes (legacy backup is thread-local; new backup is a cross-thread handle)."""

    def __init__(self, path=None):
        name = {
            "macos": "libmspeech_clipboard.dylib",
            "linux": "libmspeech_clipboard.so",
        }.get(platform_os(), "mspeech_clipboard.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"] if path is None else [path])
        self._bind()

    def _bind(self):
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_clipboard_{name}")
            fn.argtypes = argtypes
            fn.restype = RESTYPES[name]

    def assert_argtypes_cover(self) -> None:
        """Verify that the library's exported symbol set exactly matches ARGTYPES; raise AssertionError on mismatch."""
        exported = _exported_symbols(self._lib._name)
        covered = {f"mspeech_clipboard_{name}" for name in ARGTYPES}
        if exported is None:
            missing = [name for name in covered if not hasattr(self._lib, name)]
            assert not missing, f"library missing exports for ARGTYPES: {sorted(missing)}"
            return
        missing = sorted(exported - covered)
        extra = sorted(covered - exported)
        assert not missing, f"ARGTYPES missing library exports: {missing}"
        assert not extra, f"ARGTYPES declares absent library exports: {extra}"

    def abi_version(self) -> int:
        return self._lib.mspeech_clipboard_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_clipboard_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def write_text(self, text) -> int:
        """Write text to the system clipboard (clearContents + setString); returns an error code."""
        return self._lib.mspeech_clipboard_write_text(_utf8(text, "text"))

    def write_text_verified(self, text, timeout_ms=0) -> int:
        """Write text and verify (macOS reads back for exact equality; Windows only checks write success); returns an error code.

        `timeout_ms=0` uses the default 500ms (20×25ms); a negative value gives -13.
        """
        return self._lib.mspeech_clipboard_write_text_verified(
            _utf8(text, "text"), timeout_ms)

    def read_text(self) -> str:
        """Read text from the system clipboard; returns an empty string when there is no text content (not an error).

        The output buffer starts at 64KB and doubles and retries up to 4MB on `-25` (buffer too small, zero writes); other
        failure codes raise RuntimeError (message contains the error code and `last_error()`).
        """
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
        """Write PNG image bytes (clearContents + setData); empty data is rejected (-13)."""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError(f"data must be bytes, got {type(data).__name__}")
        buf = ((c.c_uint8 * len(data)).from_buffer_copy(bytes(data))
               if data else (c.c_uint8 * 0)())
        return self._lib.mspeech_clipboard_write_png(buf, len(data))

    def write_image_rgba(self, rgba, width, height, formats=0) -> int:
        """Write an RGBA image (len must equal width*height*4); returns an error code.

        `formats` bitmask: PNG=1, CF_DIB=2, CF_BITMAP=4, 0=all.
        """
        if not isinstance(rgba, (bytes, bytearray)):
            raise TypeError(f"rgba must be bytes, got {type(rgba).__name__}")
        buf = ((c.c_uint8 * len(rgba)).from_buffer_copy(bytes(rgba))
               if rgba else (c.c_uint8 * 0)())
        return self._lib.mspeech_clipboard_write_image_rgba(
            buf, len(rgba), width, height, formats)

    def backup(self) -> int:
        """Back up all formats of the current clipboard main item (overwrite save; thread-local, restore must be on the same thread)."""
        return self._lib.mspeech_clipboard_backup()

    def restore(self) -> int:
        """One-shot restore of the backup (no-op returning 0 when there is no backup); must be paired with backup on the same thread."""
        return self._lib.mspeech_clipboard_restore()

    def backup_create(self):
        """Create a cross-thread backup handle (the worker thread holds the backup); raises RuntimeError on failure.

        Returns a `ctypes.c_void_p` handle that can be passed to restore_backup on another thread; when done it must be
        destroyed with backup_destroy (call exactly once).
        """
        handle = c.c_void_p()
        code = self._lib.mspeech_clipboard_backup_create(c.byref(handle))
        if code != 0:
            raise RuntimeError(
                f"clipboard backup_create failed: {code}: {self.last_error()}")
        return handle

    def restore_backup(self, handle) -> int:
        """Restore a handle backup (may be called repeatedly and across threads); returns an error code."""
        return self._lib.mspeech_clipboard_restore_backup(handle)

    def backup_destroy(self, handle) -> int:
        """Destroy the backup handle (only once, joins the worker); returns an error code."""
        return self._lib.mspeech_clipboard_backup_destroy(handle)

    def clear(self) -> int:
        """Clear the system clipboard (clearContents)."""
        return self._lib.mspeech_clipboard_clear()

    def change_count(self) -> int:
        """Current clipboard change count (NSPasteboard changeCount truncated to int32)."""
        return self._lib.mspeech_clipboard_change_count()

    def deliver_text(self, text, mode_json=None) -> int:
        """Deliver text to the current foreground application (synchronous blocking); returns an error code.

        `mode_json` is a dict/JSON text or None (NULL is equivalent to the default
        `{"mode":"clipboard","post_action":"none"}`).
        """
        return self._lib.mspeech_clipboard_deliver_text(
            _utf8(text, "text"), _json_bytes(mode_json, "mode_json"))
