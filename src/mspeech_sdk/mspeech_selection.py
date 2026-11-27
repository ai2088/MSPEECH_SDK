# -*- encoding: utf-8 -*-
"""mspeech-selection C ABI bindings (selection capture and global monitoring, ABI 2).

Capability interfaces: synchronous capture `get_text` (macOS: AX → clipboard fallback; Windows: UIA → WM_COPY →
Ctrl+Insert → Ctrl+C), focused-element editability `is_focused_element_editable`, AX selection
range record/restore `record_focus_range` / `restore_focus_range` (macOS only), global monitor
handle `monitor_create/start/stop/destroy`, raw mouse events
`monitor_set_mouse_callback` / `monitor_set_mouse_move_enabled`, and permission query
`check_permissions`.

Callback conventions: selection events `SELECTION_CB(json, user)`; `json` is a
`c_char_p` of UTF-8 JSON text, and the pointer is valid only during this callback; the caller must dereference it inside the callback (e.g. `json.loads`)
and save the result itself. Raw mouse events `SELECTION_MOUSE_CB(event_type, x, y, button, flags, user)`:
event_type 1 down / 2 up / 3 drag / 4 move / 5 scroll (constants `MOUSE_EVENT_*`);
x / y are screen coordinates (top-left origin); button 0 left / 1 right / 2 middle, -1 for move and scroll;
flags are platform-native bits (macOS CGEventFlags / Windows LLMHF_*), not guaranteed to be consistent across platforms.
4=move is disabled by default; `monitor_set_mouse_move_enabled` with a non-zero value enables it; down/up/drag/scroll
are not affected by this switch.

Callback threads differ per platform: on macOS, both selection and raw mouse events run on the main thread (main queue); on Windows, selection events run on the
library-internal capture thread, and raw mouse events run on the WH_MOUSE_LL hook thread (**must not block**); callbacks should
return quickly; do not block or re-enter the monitoring/capture interfaces.

Event JSON schema (callback `json` parameter):
`{"action":"selection","text":"...","bundle_id":"...","start_top_x":...,
 "start_top_y":...,"end_bottom_x":...,"end_bottom_y":...,"detect_type":N,
 "pos_level":N,"method":N}`
Field contract (identical on both platforms): detect_type 1 drag / 2 double-click / 3 Shift+click; method 11 UIA /
99 clipboard chain; pos_level 1 mouse-only / 3 full selection (0 when there is no gesture).

get_text output JSON (on success): `{"text":...,"bounds":{"start_top_x":...,
"start_top_y":...,"end_bottom_x":...,"end_bottom_y":...},"editable":1/0/-1,
"bundle_id":...,"detect_type":0,"method":0}`; when there is no selected text, text is an empty string and 0 is returned.
Synchronous capture has no gesture information; detect_type and method are fixed at 0.

is_focused_element_editable returns 1 editable / 0 read-only / -1 unknown (-1 is a valid output,
and the function returns 0); the main-thread dispatch semantics on macOS are the same as get_text (10s timeout → -30); on Windows,
detection runs directly on the calling thread.

record_focus_range / restore_focus_range take effect only on macOS (-26 on other platforms): during selection capture,
the focused element + kAXSelectedTextRange are backed up, and before replacement they are written back and read back for confirmation; no backup -21,
write/read-back failure -30, accessibility not authorized -33.

check_permissions outputs JSON: `{"accessibility":bool,"input_monitoring":bool}`;
on macOS, input_monitoring takes effect only after the app is restarted following authorization; on Windows it is always true.

Threading model: event callback threads differ per platform (macOS main thread / Windows library-internal capture thread); macOS's
`get_text` main-thread dispatch is done inside the library (the host must periodically pump the main run loop, otherwise a 10s timeout gives -30);
on Windows it executes directly on the calling thread; handles are not thread-safe; `monitor_destroy` is recommended to be called after `stop`
(single-shot semantics: the handle becomes invalid immediately after destruction, and any further use is undefined behavior); process-level single monitor
(only one Running handle is allowed per process at a time; a second start → -28).

Return values are uniformly int32 error codes (the set actually used by this library):
- 0 success; -13 invalid argument; -21 stop when the handle is not monitoring; -25 output buffer too small (zero writes);
- -26 platform not supported; -28 busy (already monitoring / process-level single monitor occupied);
- -30 system call failed (main-thread dispatch failed / monitor start failed with all permissions present);
- -33 insufficient permissions (accessibility / input monitoring missing); -99 FFI boundary panic fallback.

Convenience-layer error semantics: `get_text()` / `check_permissions()` /
`is_focused_element_editable()` raise RuntimeError on failure (the message contains the error code and
`last_error()`); `monitor_create` / `monitor_set_mouse_callback` raise
RuntimeError on failure; `monitor_start/stop/destroy` and `monitor_set_mouse_move_enabled`
return the raw error code.
"""
import contextlib
import ctypes as c
import json
import subprocess
import sys

from ._loader import load_library, platform_dir, platform_os

# Selection event callback (`json` is UTF-8 JSON + NUL; the pointer is valid only during this callback).
SELECTION_CB = c.CFUNCTYPE(None, c.c_char_p, c.c_void_p)
# Raw mouse event callback (event_type, x, y, button, flags, user).
SELECTION_MOUSE_CB = c.CFUNCTYPE(
    None, c.c_int32, c.c_double, c.c_double, c.c_int32, c.c_int32, c.c_void_p)
P = c.c_void_p

# Raw mouse event types (first argument of SELECTION_MOUSE_CB).
MOUSE_EVENT_DOWN = 1
MOUSE_EVENT_UP = 2
MOUSE_EVENT_DRAG = 3
MOUSE_EVENT_MOVE = 4
MOUSE_EVENT_SCROLL = 5

# button values; move / scroll events are MOUSE_BUTTON_NONE.
MOUSE_BUTTON_LEFT = 0
MOUSE_BUTTON_RIGHT = 1
MOUSE_BUTTON_MIDDLE = 2
MOUSE_BUTTON_NONE = -1

# All 13 exports: name -> argtypes (restype see RESTYPES; symbol prefix mspeech_selection_).
ARGTYPES = {
    "abi_version": [],
    "last_error": [c.c_char_p, c.c_int32],
    "get_text": [c.c_char_p, c.c_int32],
    "is_focused_element_editable": [c.POINTER(c.c_int32)],
    "record_focus_range": [],
    "restore_focus_range": [],
    "monitor_create": [SELECTION_CB, P, c.POINTER(c.c_void_p)],
    "monitor_start": [P],
    "monitor_set_mouse_callback": [P, SELECTION_MOUSE_CB, P],
    "monitor_set_mouse_move_enabled": [P, c.c_int32],
    "monitor_stop": [P],
    "monitor_destroy": [P],
    "check_permissions": [c.c_char_p, c.c_int32],
}

# All exports uniformly return int32 error codes.
RESTYPES = {name: c.c_int32 for name in ARGTYPES}

# JSON output buffer: starts at 64KB; on -25 (buffer too small, zero writes) doubles and retries, capped at 4MB
# (get_text's text may be long; the permissions JSON is far smaller than the starting size).
_OUT_INITIAL = 64 * 1024
_OUT_MAX = 4 * 1024 * 1024
_BUFFER_TOO_SMALL = -25


def _exported_symbols(path: str):
    """Enumerate the `mspeech_selection_*` export names in the library; returns None when nm/dumpbin is unavailable."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["nm", "-gU", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1].lstrip("_")
                    for line in out.splitlines() if "mspeech_selection_" in line}
        if sys.platform.startswith("linux"):
            out = subprocess.run(["nm", "-D", "--defined-only", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_selection_" in line}
        if sys.platform.startswith("win"):
            out = subprocess.run(["dumpbin", "/exports", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_selection_" in line}
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class SelectionLib:
    """Load the library + bind argtypes + hold callback references per handle to prevent GC.

    The handle returned by `monitor_create` is a `c_void_p`; callback ownership is held per handle,
    and references are removed synchronously on destroy (single-shot destroy semantics; the handle must not be reused after destruction).
    """

    def __init__(self, path=None):
        self._callbacks = {}
        self._mouse_callbacks = {}
        name = {
            "macos": "libmspeech_selection.dylib",
            "linux": "libmspeech_selection.so",
        }.get(platform_os(), "mspeech_selection.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"] if path is None else [path])
        self._bind()

    def _bind(self):
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_selection_{name}")
            fn.argtypes = argtypes
            fn.restype = RESTYPES[name]

    def assert_argtypes_cover(self) -> None:
        """Verify that the library's exported symbol set exactly matches ARGTYPES; raise AssertionError on mismatch."""
        exported = _exported_symbols(self._lib._name)
        covered = {f"mspeech_selection_{name}" for name in ARGTYPES}
        if exported is None:
            missing = [name for name in covered if not hasattr(self._lib, name)]
            assert not missing, f"library missing exports for ARGTYPES: {sorted(missing)}"
            return
        missing = sorted(exported - covered)
        extra = sorted(covered - exported)
        assert not missing, f"ARGTYPES missing library exports: {missing}"
        assert not extra, f"ARGTYPES declares absent library exports: {extra}"

    def abi_version(self) -> int:
        return self._lib.mspeech_selection_abi_version()

    def last_error(self) -> str:
        buf = c.create_string_buffer(1024)
        self._lib.mspeech_selection_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def _out_json(self, name: str) -> dict:
        """Call a JSON-output interface; returns a dict on success, raises RuntimeError on failure.

        The output buffer starts at 64KB and doubles and retries on `-25` (buffer too small, zero writes) up to 4MB.
        """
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
            raise RuntimeError(
                f"selection {name} failed: {code}: {self.last_error()}")
        text = buf.value.decode("utf-8", "replace")
        try:
            return json.loads(text) if text else {}
        except ValueError:
            raise RuntimeError(f"selection {name} 返回非法 JSON: {text!r}") from None

    def get_text(self) -> dict:
        """Synchronous capture (AX → clipboard fallback; 10s timeout); returns the output JSON dict.

        When there is no selected text, `text` is an empty string (returns 0, not an error); timeout / dispatch failure
        raises RuntimeError.
        """
        return self._out_json("get_text")

    def check_permissions(self) -> dict:
        """Query permission status; returns `{"accessibility":bool,"input_monitoring":bool}`."""
        return self._out_json("check_permissions")

    def is_focused_element_editable(self) -> int:
        """Check whether the focused element is editable: returns 1 editable / 0 read-only / -1 unknown.

        -1 is a valid output value (returns 0 for success); the main-thread dispatch semantics on macOS are the same as get_text
        (the host must pump the main run loop, otherwise a 10s timeout gives -30). Raises RuntimeError on failure.
        """
        out = c.c_int32()
        code = self._lib.mspeech_selection_is_focused_element_editable(c.byref(out))
        if code != 0:
            raise RuntimeError(
                f"selection is_focused_element_editable failed: {code}: {self.last_error()}")
        return out.value

    def record_focus_range(self) -> int:
        """Record the AX selection range of the current focused element (macOS only); returns 0 or a negative error code.

        Called when a selection capture occurs; returns -26 on other platforms, and -21 when there is no focused element/no selection.
        The record is used by replace mode to restore the selected state after the source app loses key.
        """
        return self._lib.mspeech_selection_record_focus_range()

    def restore_focus_range(self) -> int:
        """Restore the focused element's selection using the most recently recorded range (macOS only); returns 0 or a negative error code.

        No backup -21; write or read-back mismatch -30; accessibility not authorized -33. On success the backup is retained,
        so it can be retried while polling.
        """
        return self._lib.mspeech_selection_restore_focus_range()

    def monitor_create(self, callback, user=None):
        """Create a monitor handle (pure in-memory operation; does not start monitoring); returns the handle.

        `callback` is required; `None` is equivalent to a NULL callback (an empty pointer is constructed without an argument, and the library side returns -13);
        `user` is passed through as a `c_void_p` to the callback's second parameter; callback ownership is held per handle,
        and it must not be released early before destroy.
        """
        cb = SELECTION_CB() if callback is None else SELECTION_CB(callback)
        handle = c.c_void_p()
        ret = self._lib.mspeech_selection_monitor_create(cb, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"selection monitor create failed: {ret}: {self.last_error()}")
        self._callbacks[handle.value] = cb
        return handle

    def monitor_set_mouse_callback(self, handle, callback, user=None):
        """Register/clear the raw mouse event callback (`callback` of None clears it); returns an error code.

        The callback fires only while the monitor is Running; this can be called after create, before start, or while Running.
        4=move events are disabled by default (see `monitor_set_mouse_move_enabled`). Callback ownership is held per
        handle until destroy; registration/clearing failure raises RuntimeError.
        """
        cb = SELECTION_MOUSE_CB() if callback is None else SELECTION_MOUSE_CB(callback)
        ret = self._lib.mspeech_selection_monitor_set_mouse_callback(handle, cb, user)
        if ret != 0:
            raise RuntimeError(
                f"selection monitor set mouse callback failed: {ret}: {self.last_error()}")
        key = handle.value if isinstance(handle, c.c_void_p) else None
        if key is not None:
            if callback is None:
                self._mouse_callbacks.pop(key, None)
            else:
                self._mouse_callbacks[key] = cb
        return ret

    def monitor_set_mouse_move_enabled(self, handle, enabled=True) -> int:
        """Enable/disable raw mouse 4=move events (non-zero enables, disabled by default); returns an error code.

        down/up/drag/scroll are not affected by this switch; this can be called after create, before start, or while Running.
        """
        return self._lib.mspeech_selection_monitor_set_mouse_move_enabled(
            handle, 1 if enabled else 0)

    def monitor_start(self, handle) -> int:
        """Start global monitoring (permission-aware; process-level single monitor).

        Missing permissions → -33 (macOS); this handle already monitoring or occupied by another Running handle → -28; all permissions present
        but start still fails → -30. Event callback threads differ per platform: selection events on the macOS main thread (main queue) /
        Windows library-internal capture thread; raw mouse events on the macOS main thread / Windows WH_MOUSE_LL hook thread.
        """
        return self._lib.mspeech_selection_monitor_start(handle)

    def monitor_stop(self, handle) -> int:
        """Stop global monitoring (blocks until the background native thread exits); not monitoring → -21.

        Before returning, the library clears the selection/mouse callback registrations (references on the Python side are retained until destroy).
        """
        return self._lib.mspeech_selection_monitor_stop(handle)

    def monitor_destroy(self, handle) -> int:
        """Destroy the monitor handle (single-shot semantics; automatically stops first if running); synchronously removes the selection/mouse callback references.

        Recommended to call on the main thread, after `monitor_stop` (see "Threading model" in the module documentation).
        """
        ret = self._lib.mspeech_selection_monitor_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
            self._mouse_callbacks.pop(handle.value, None)
        return ret

    @contextlib.contextmanager
    def monitor(self, callback, user=None):
        """Monitor handle lifecycle context manager: enters create, exits destroy (auto-stops).

        Usage: `with sel.monitor(on_event) as handle: sel.monitor_start(handle)`.
        """
        handle = self.monitor_create(callback, user)
        try:
            yield handle
        finally:
            self.monitor_destroy(handle)

    def callback_count(self) -> int:
        return len(self._callbacks)
