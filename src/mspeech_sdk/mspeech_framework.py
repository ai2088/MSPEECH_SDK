# -*- encoding: utf-8 -*-
"""mspeech-framework C ABI bindings (Plan 2d).

Callback data conventions: event/action are 8-byte little-endian i64; info is raw bytes; audio is
(audio_type, channel, bytes). All methods return 0 or a negative error code.

Note: some early-exit paths in the framework C ABI (e.g. create/command argument validation) may not write
last_error, in which case last_error() returns an empty string.
"""
import ctypes as c

from ._loader import load_library, platform_dir, platform_os

WRITE_CB = c.CFUNCTYPE(c.c_int32, c.POINTER(c.c_uint8), c.c_int32, c.c_void_p)
VALUE_CB = c.CFUNCTYPE(None, c.c_int32, c.POINTER(c.c_uint8), c.c_int32, c.c_void_p)
AUDIO_CB = c.CFUNCTYPE(None, c.c_int32, c.c_int32, c.POINTER(c.c_uint8), c.c_int32, c.c_void_p)

P = c.c_void_p
U8P = c.POINTER(c.c_uint8)


class FrameworkConfig(c.Structure):
    _fields_ = [
        ("mac", c.c_char_p),
        ("known_protocol_type", c.c_int32),
        ("user_data", c.c_void_p),
        ("write_cb", WRITE_CB),
        ("event_cb", VALUE_CB),
        ("action_cb", VALUE_CB),
        ("info_cb", VALUE_CB),
        ("audio_cb", AUDIO_CB),
    ]


# All 66 exports: name -> argtypes (restype is uniformly i32).
ARGTYPES = {
    # Lifecycle
    "abi_version": [],
    "create": [c.POINTER(FrameworkConfig), c.POINTER(c.c_void_p)],
    "destroy": [P],
    "close": [P],
    "append_data": [P, U8P, c.c_uint32],
    "handshake": [P],
    "state": [P],
    "last_error": [c.c_char_p, c.c_uint32],
    # Commands with no extra arguments (26, all take handle)
    "get_protocol_version": [P],
    "get_dpi": [P],
    "get_touchpad_sensitivity": [P],
    "get_agent_mode": [P],
    "set_task_status_clear": [P],
    "start_record": [P],
    "stop_record": [P],
    "get_battery": [P],
    "get_device_version": [P],
    "get_dongle_version": [P],
    "get_device_macaddr": [P],
    "get_dongle_macaddr": [P],
    "get_device_product_no": [P],
    "start_sincheck": [P],
    "get_theme": [P],
    "get_flip_page": [P],
    "get_subtitle_status": [P],
    "get_work_mode": [P],
    "get_slave_device_version": [P],
    "slave_ota_command": [P, c.c_uint8, U8P, U8P, c.c_uint32],
    "get_polling_rate": [P],
    "get_laser_mode": [P],
    "get_wheel_mode": [P],
    "get_player_volume": [P],
    "get_time_heart_beat": [P],
    "get_adaptive_modulation": [P],
    "get_unsynced_file_count": [P],
    "set_os_type": [P],
    # Single-value u32 commands (13)
    "set_dpi": [P, c.c_uint32],
    "set_touchpad_sensitivity": [P, c.c_uint32],
    "set_polling_rate": [P, c.c_uint32],
    "set_sleep_time": [P, c.c_uint32],
    "set_flip_page": [P, c.c_uint32],
    "set_laser_mode": [P, c.c_uint32],
    "set_wheel_mode": [P, c.c_uint32],
    "set_player_volume": [P, c.c_uint32],
    "player_play": [P, c.c_uint32],
    "set_time_heart_beat": [P, c.c_uint32],
    "set_adaptive_modulation": [P, c.c_uint32],
    "set_utc_timestamp": [P, c.c_uint32],
    "set_handshake_info": [P, c.c_uint32],
    # Commands with composite arguments (19)
    "get_wifi_credentials": [P, c.c_char_p, c.c_uint32, c.c_char_p, c.c_uint32],
    "start_ota": [P, U8P, c.c_uint32, U8P, c.c_uint32],
    "update_ota_data": [P, U8P, c.c_uint32],
    "end_ota": [P, c.c_uint8],
    "set_led_rgb": [P, c.c_uint8, c.c_uint32, U8P, c.c_uint32],
    "set_vibration": [P, c.c_uint8, c.c_uint8, c.c_uint8, c.c_uint32],
    "get_custom_key": [P, c.c_uint8],
    "set_custom_key": [P, c.c_uint8, c.c_uint8, c.c_uint8, U8P, c.c_uint32],
    "get_led_intensity": [P, c.c_uint8],
    "set_led_intensity": [P, c.c_uint8, c.c_uint8],
    "get_rgb_backlight_param": [P, c.c_uint8],
    "set_rgb_backlight_param": [P, c.c_uint8, c.c_uint8],
    "set_ftp_transfer": [P, c.c_uint8],
    "heart_beat": [P, c.c_uint8],
    "set_agent_mode": [P, c.c_uint8, c.c_char_p],
    "set_task_status_snapshot": [P, c.c_uint16, U8P, c.c_uint32],
    "set_task_status_state_set": [P, c.c_uint32, c.c_uint8],
    "set_record_channel_size": [P, c.c_uint32],
    "write_device_mac": [P, c.c_char_p],
}


class FrameworkLib:
    _instance = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if getattr(self, "_lib", None) is not None:
            return
        self._callbacks = {}
        name = {
            "macos": "libmspeech_framework.dylib",
            "linux": "libmspeech_framework.so",
        }.get(platform_os(), "mspeech_framework.dll")
        self._lib = load_library([f"{platform_dir()}/{name}"])
        self._bind_commands()

    def _bind_commands(self):
        for name, argtypes in ARGTYPES.items():
            fn = getattr(self._lib, f"mspeech_framework_{name}")
            fn.argtypes = argtypes
            fn.restype = c.c_int32

    # ---- Lifecycle ----
    def abi_version(self) -> int:
        return self._lib.mspeech_framework_abi_version()

    def create(self, mac: str, write_cb=None, user=None, known_protocol_type=-1,
               event_cb=None, action_cb=None, info_cb=None, audio_cb=None):
        write = WRITE_CB(write_cb) if write_cb else WRITE_CB()
        event = VALUE_CB(event_cb) if event_cb else VALUE_CB()
        action = VALUE_CB(action_cb) if action_cb else VALUE_CB()
        info = VALUE_CB(info_cb) if info_cb else VALUE_CB()
        audio = AUDIO_CB(audio_cb) if audio_cb else AUDIO_CB()
        config = FrameworkConfig(
            mac=mac.encode(),
            known_protocol_type=known_protocol_type,
            user_data=user,
            write_cb=write,
            event_cb=event,
            action_cb=action,
            info_cb=info,
            audio_cb=audio,
        )
        handle = c.c_void_p()
        ret = self._lib.mspeech_framework_create(c.byref(config), c.byref(handle))
        if ret != 0:
            raise RuntimeError(f"framework create failed: {ret}: {self.last_error()}")
        # Callback ownership is held per handle: the Rust side stores the raw function pointer, and the Python side must not release it early
        self._callbacks[handle.value] = (write, event, action, info, audio)
        return handle

    def destroy(self, handle):
        ret = self._lib.mspeech_framework_destroy(handle)
        if isinstance(handle, c.c_void_p):
            self._callbacks.pop(handle.value, None)
        return ret

    def close(self, handle):
        return self._lib.mspeech_framework_close(handle)

    def append_data(self, handle, data: bytes):
        buf = (c.c_uint8 * len(data)).from_buffer_copy(data) if data else (c.c_uint8 * 0)()
        return self._lib.mspeech_framework_append_data(handle, buf, len(data))

    def handshake(self, handle):
        return self._lib.mspeech_framework_handshake(handle)

    def state(self, handle) -> int:
        """Session state: 0 Idle / 1 Probing / 2 Authenticating / 3 Handshaking /
        4 Ready / 5 Unsupported / 6 Failed; returns a negative error code on timeout or error."""
        return self._lib.mspeech_framework_state(handle)

    def callback_count(self) -> int:
        return len(self._callbacks)

    def last_error(self) -> str:
        """Text of the most recent error; returns an empty string when some early-exit paths did not write it."""
        buf = c.create_string_buffer(256)
        self._lib.mspeech_framework_last_error(buf, len(buf))
        return buf.value.decode("utf-8", "replace")

    # ---- Composite-argument convenience methods ----
    def get_wifi_credentials(self, handle):
        """Returns (ssid, password); returns None if there are no credentials or on failure."""
        ssid = c.create_string_buffer(256)
        password = c.create_string_buffer(256)
        ret = self._lib.mspeech_framework_get_wifi_credentials(
            handle, ssid, len(ssid), password, len(password))
        if ret != 0:
            return None
        return ssid.value.decode("utf-8", "replace"), password.value.decode("utf-8", "replace")

    def start_ota(self, handle, session: bytes, firmware: bytes):
        """session must be 16 bytes, firmware may be empty; returns 0/a negative error code."""
        session = bytes(session)
        firmware = bytes(firmware)
        session_buf = (c.c_uint8 * len(session)).from_buffer_copy(session) if session else (c.c_uint8 * 0)()
        firmware_buf = (c.c_uint8 * len(firmware)).from_buffer_copy(firmware) if firmware else (c.c_uint8 * 0)()
        return self._lib.mspeech_framework_start_ota(
            handle, session_buf, len(session), firmware_buf, len(firmware))

    # ---- Commands (return an int error code; 0 means success) ----
    def __getattr__(self, item):
        if item.startswith("_"):
            raise AttributeError(item)
        fn = getattr(self._lib, f"mspeech_framework_{item}", None)
        if fn is None:
            raise AttributeError(item)
        return fn


def decode_value(ptr, size) -> int:
    """Decodes the 8-byte little-endian i64 of event/action callback data."""
    raw = c.string_at(ptr, size)
    return int.from_bytes(raw, "little", signed=True)


def decode_bytes(ptr, size) -> bytes:
    return c.string_at(ptr, size)
