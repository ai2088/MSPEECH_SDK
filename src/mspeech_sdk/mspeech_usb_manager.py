# -*- encoding: utf-8 -*-
"""mspeech-usb-manager C ABI bindings. event: (code, bytes); write: (bytes)."""
import ctypes as c

from ._loader import load_library, platform_dir, platform_os

EVENT_CB = c.CFUNCTYPE(None, c.c_int32, c.POINTER(c.c_uint8), c.c_int32, c.c_void_p)
WRITE_CB = c.CFUNCTYPE(c.c_int32, c.POINTER(c.c_uint8), c.c_int32, c.c_void_p)


class UsbManagerLib:
    def __init__(self, path=None):
        self._callbacks = {}
        name = {
            "macos": "libmspeech_usb_manager.dylib",
            "linux": "libmspeech_usb_manager.so",
        }.get(platform_os(), "mspeech_usb_manager.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"] if path is None else [path])
        for fn_name, argtypes in [
            ("mspeech_usb_manager_create", [c.c_int32, EVENT_CB, WRITE_CB, c.c_void_p, c.POINTER(c.c_void_p)]),
            ("mspeech_usb_manager_destroy", [c.c_void_p]),
            ("mspeech_usb_manager_append_data", [c.c_void_p, c.POINTER(c.c_uint8), c.c_uint32]),
            ("mspeech_usb_manager_convert_to_usb_data", [c.c_void_p, c.POINTER(c.c_uint8), c.POINTER(c.c_uint8), c.c_uint32]),
            ("mspeech_usb_manager_scan_device", [c.c_void_p, c.c_uint32, c.c_uint8]),
            ("mspeech_usb_manager_get_connected_device", [c.c_void_p]),
            ("mspeech_usb_manager_connect_device", [c.c_void_p, c.POINTER(c.c_uint8)]),
            ("mspeech_usb_manager_remove_device", [c.c_void_p, c.POINTER(c.c_uint8)]),
            ("mspeech_usb_manager_reset_device", [c.c_void_p]),
            ("mspeech_usb_manager_get_master_product_no", [c.c_void_p]),
            ("mspeech_usb_manager_get_master_version", [c.c_void_p]),
            ("mspeech_usb_manager_get_master_mac", [c.c_void_p]),
            ("mspeech_usb_manager_start_ota", [c.c_void_p, c.POINTER(c.c_uint8), c.c_uint32, c.POINTER(c.c_uint8), c.c_uint32]),
            ("mspeech_usb_manager_end_ota", [c.c_void_p, c.c_uint8]),
            ("mspeech_usb_manager_last_error", [c.c_char_p, c.c_uint32]),
            ("mspeech_usb_manager_ota_step", [c.c_void_p]),
        ]:
            getattr(self._lib, fn_name).argtypes = argtypes
            getattr(self._lib, fn_name).restype = c.c_int32 if fn_name != "mspeech_usb_manager_ota_step" else c.c_uint16
        self._lib.mspeech_usb_manager_abi_version.restype = c.c_int32

    def create(self, device_type: int, event_cb, write_cb, user=None):
        event = EVENT_CB(event_cb)
        write = WRITE_CB(write_cb)
        handle = c.c_void_p()
        ret = self._lib.mspeech_usb_manager_create(device_type, event, write,
                                                   user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"usb_manager create failed: {ret}: {self.last_error()}")
        # Callback ownership is held per handle: the Rust side stores the raw function pointer, and the Python side must not release it early
        self._callbacks[handle.value] = (event, write)
        return handle

    def destroy(self, handle):
        ret = self._lib.mspeech_usb_manager_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def callback_count(self) -> int:
        return len(self._callbacks)

    def last_error(self) -> str:
        buf = c.create_string_buffer(256)
        self._lib.mspeech_usb_manager_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    def __getattr__(self, item):
        if item.startswith("_"):
            raise AttributeError(item)
        fn = getattr(self._lib, f"mspeech_usb_manager_{item}", None)
        if fn is None:
            raise AttributeError(item)
        return fn
