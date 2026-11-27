# -*- encoding: utf-8 -*-
"""mspeech-device-manager C ABI bindings (externally only create/start + callbacks + property read/write are needed).

Callback data convention: numeric code is an 8-byte little-endian i64, JSON/info is raw bytes.
`stop` only stops scanning/disconnects/clears sessions (the handle can be `start`ed again); threads are closed in `destroy`.
"""
import ctypes as c
import json
import subprocess
import sys

from ._loader import load_library, platform_dir, platform_os

# Device event callback: code, data, size, key, command_id, user
# (Parameter-by-parameter alignment with MspeechDmCallback in sdk/include/mspeech_device_manager.h).
DM_CB = c.CFUNCTYPE(
    None, c.c_int32, c.POINTER(c.c_uint8), c.c_int32, c.c_char_p, c.c_uint32, c.c_void_p)

P = c.c_void_p
U8P = c.POINTER(c.c_uint8)
I64P = c.POINTER(c.c_int64)


def _key_bytes(key) -> bytes:
    """Session key → C text parameter (`c_char_p` only accepts bytes; already-encoded arguments are also supported)."""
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


# All 57 exports: name -> argtypes (see RESTYPES for restype).
ARGTYPES = {
    # Lifecycle
    "abi_version": [],
    "build_info_json": [c.c_char_p, c.c_uint32],
    "create": [c.POINTER(DmConfig), DM_CB, P, c.POINTER(c.c_void_p)],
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
    "abort_slave_ota": [P, c.c_char_p],
    "get_device_info_json": [P, c.c_char_p, c.c_char_p, c.c_int32],
    "list_devices_json": [P, c.c_char_p, c.c_int32],
    "get_all_devices_json": [c.c_char_p, c.c_int32],
    "get_custom_key": [P, c.c_char_p, c.c_uint8, c.c_char_p, c.c_int32],
    "last_error": [c.c_char_p, c.c_uint32],
    # Cached getters (out is int64)
    "get_battery": [P, c.c_char_p, I64P],
    "get_dpi": [P, c.c_char_p, I64P],
    "get_polling_rate": [P, c.c_char_p, I64P],
    "get_work_mode": [P, c.c_char_p, I64P],
    "get_flip_page": [P, c.c_char_p, I64P],
    "get_laser_mode": [P, c.c_char_p, I64P],
    "get_led_intensity": [P, c.c_char_p, I64P],
    "get_touchpad_sensitivity": [P, c.c_char_p, I64P],
    # u32 setter
    "set_dpi": [P, c.c_char_p, c.c_uint32],
    "set_polling_rate": [P, c.c_char_p, c.c_uint32],
    "set_sleep_time": [P, c.c_char_p, c.c_uint32],
    "set_flip_page": [P, c.c_char_p, c.c_uint32],
    "set_laser_mode": [P, c.c_char_p, c.c_uint32],
    "set_wheel_mode": [P, c.c_char_p, c.c_uint32],
    "set_touchpad_sensitivity": [P, c.c_char_p, c.c_uint32],
    "set_utc_timestamp": [P, c.c_char_p, c.c_uint32],
    # (index, value) setter
    "set_led_intensity": [P, c.c_char_p, c.c_uint8, c.c_uint8],
    "set_rgb_backlight_param": [P, c.c_char_p, c.c_uint8, c.c_uint8],
    # Composite parameters
    "set_led_rgb": [P, c.c_char_p, c.c_uint8, c.c_uint32, U8P, c.c_uint32],
    "set_custom_key": [P, c.c_char_p, c.c_uint8, c.c_uint8, c.c_uint8, U8P, c.c_uint32],
    "write_device_mac": [P, c.c_char_p, c.c_char_p],
    # Agent / task screen
    "set_agent_mode": [P, c.c_char_p, c.c_uint8, c.c_char_p],
    "get_agent_mode": [P, c.c_char_p],
    "set_task_status_clear": [P, c.c_char_p],
    "set_task_status_snapshot": [P, c.c_char_p, c.c_uint16, U8P, c.c_uint32],
    "set_task_status_state_set": [P, c.c_char_p, c.c_uint32, c.c_uint8],
    # Recording / OTA
    "start_record": [P, c.c_char_p],
    "stop_record": [P, c.c_char_p],
    "start_ota": [P, c.c_char_p, c.c_char_p],
    "end_ota": [P, c.c_char_p],
    "start_receiver_ota": [P, c.c_char_p, c.c_char_p],
    "end_receiver_ota": [P, c.c_char_p],
    # Multi-link dongle
    "scan_dongle_device": [P, c.c_char_p, U8P, c.c_uint32, c.c_uint8],
    "connect_dongle_device": [P, c.c_char_p, U8P],
    "remove_dongle_device": [P, c.c_char_p, U8P],
    "request_connected_devices": [P, c.c_char_p],
    "reset_dongle_device": [P, c.c_char_p],
    # Quick transfer (FTP hotspot / WiFi credentials)
    "set_ftp_transfer": [P, c.c_char_p, c.c_int32],
    "set_ftp_transfer_with_id": [P, c.c_char_p, c.c_int32],
    "get_unsynced_file_count": [P, c.c_char_p],
    "set_unsynced_file_count": [P, c.c_char_p, c.c_uint32],
    "get_wifi_credentials": [P, c.c_char_p, c.c_char_p, c.c_int32, c.c_char_p, c.c_int32],
}

# All exports uniformly return an int32 error code.
RESTYPES = {name: c.c_int32 for name in ARGTYPES}


def _exported_symbols(path: str):
    """Enumerate the `mspeech_dm_*` export names in the library; returns None when nm/dumpbin is unavailable."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["nm", "-gU", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1].lstrip("_")
                    for line in out.splitlines() if "mspeech_dm_" in line}
        if sys.platform.startswith("win"):
            out = subprocess.run(["dumpbin", "/exports", str(path)], capture_output=True,
                                 text=True, timeout=10, check=True).stdout
            return {line.split()[-1]
                    for line in out.splitlines() if "mspeech_dm_" in line}
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class DeviceManagerLib:
    def __init__(self, path=None):
        self._callbacks = {}
        name = {
            "macos": "libmspeech_device_manager.dylib",
            "linux": "libmspeech_device_manager.so",
        }.get(platform_os(), "mspeech_device_manager.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"] if path is None else [path])
        self._bind()

    def _bind(self):
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_dm_{name}")
            fn.argtypes = argtypes
            fn.restype = RESTYPES[name]

    def assert_argtypes_cover(self) -> None:
        """Validate that the library's exported symbol set exactly matches ARGTYPES; raise AssertionError on any mismatch."""
        exported = _exported_symbols(self._lib._name)
        covered = {f"mspeech_dm_{name}" for name in ARGTYPES}
        if exported is None:
            missing = [name for name in covered if not hasattr(self._lib, name)]
            assert not missing, f"library missing exports for ARGTYPES: {sorted(missing)}"
            return
        missing = sorted(exported - covered)
        extra = sorted(covered - exported)
        assert not missing, f"ARGTYPES missing library exports: {missing}"
        assert not extra, f"ARGTYPES declares absent library exports: {extra}"

    def abi_version(self) -> int:
        return self._lib.mspeech_dm_abi_version()

    def create(self, config: DmConfig, callback, user=None):
        cb = DM_CB(callback)
        handle = c.c_void_p()
        ret = self._lib.mspeech_dm_create(c.byref(config), cb, user, c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"dm create failed: {ret}: {self.last_error()}")
        # Callback ownership is held per handle: the Rust side keeps the raw function pointer; the Python side must not release it early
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

    def device_count(self, handle) -> int:
        return self._lib.mspeech_dm_device_count(handle)

    def connect(self, handle, key) -> int:
        """Connect a session (`key` is str or bytes)."""
        return self._lib.mspeech_dm_connect(handle, _key_bytes(key))

    def disconnect(self, handle, key) -> int:
        """Disconnect a session (`key` is str or bytes; for t2 sub-devices this sends REMOVE_DEVICE).

        After ctypes sets argtypes, `c_char_p` only accepts bytes; passing a str directly raises
        `argument 2: TypeError: wrong type`.
        """
        return self._lib.mspeech_dm_disconnect(handle, _key_bytes(key))

    def refresh_device_info(self, handle, key: str) -> int:
        return self._lib.mspeech_dm_refresh_device_info(handle, key.encode())

    refresh = refresh_device_info

    def get_unsynced_file_count(self, handle, key) -> int:
        """Query the number of unsynced files; the result is returned asynchronously via action 0x9D and a snapshot field."""
        return self._lib.mspeech_dm_get_unsynced_file_count(handle, _key_bytes(key))

    def get_device_info(self, handle, key: str):
        """Snapshot dict for key; returns None for an unknown key/failure."""
        buf = c.create_string_buffer(65536)
        ret = self._lib.mspeech_dm_get_device_info_json(handle, key.encode(), buf, len(buf))
        if ret < 0:
            return None
        return json.loads(buf.value.decode("utf-8"))

    def list_devices(self, handle):
        """Snapshot dict of all sessions: `{key: snapshot}`; returns None on failure."""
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

    def get_custom_key(self, handle, key: str, index: int = 1):
        """Cached custom key response (11-byte array); returns None for an unknown key/missing cache."""
        buf = c.create_string_buffer(256)
        ret = self._lib.mspeech_dm_get_custom_key(handle, key.encode(), index, buf, len(buf))
        if ret < 0:
            return None
        return json.loads(buf.value.decode("utf-8"))

    def callback_count(self) -> int:
        return len(self._callbacks)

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
