/**
 * @file mspeech_errors.h
 * @brief Unified error code definitions for the mspeech SDK.
 *
 * mspeech-ble / mspeech-framework / mspeech-usb-manager / mspeech-device-manager
 * Exported functions uniformly return the error codes in this header:
 *   - 0 indicates a successful call;
 *   - Negative values indicate failure; the failure reason can be read via the corresponding library's `mspeech_*_last_error()`.
 *
 * mspeech-usb / mspeech-pcm use boolean semantics (returning 0/1) for legacy interface compatibility and do not use these error codes.
 *
 * Numbering notes: -9/-10/-18/-19/-24 are historically reserved slots, currently unused;
 * Timeouts uniformly use -12 (no separate -24, to avoid synonymous duplication);
 * -29/-30/-31 are used by the cloud capability libraries (spark/voice/translator/ocr)
 * (-30 is also reused by mspeech-clipboard for system call/platform operation failures);
 * -32 is used by audio playback (mspeech-tts);
 * -33 indicates insufficient permissions (missing accessibility/input monitoring/screen recording).
 */

#ifndef MSPEECH_ERRORS_H
#define MSPEECH_ERRORS_H

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Unified SDK error codes.
 */
typedef enum mspeech_error_code {
    /** Success */
    MSPEECH_ERR_SUCCESS = 0,
    /** Device not found (BLE scan/connect, USB device match failure) */
    MSPEECH_ERR_DEVICE_NOT_FOUND = -1,
    /** Connection failed */
    MSPEECH_ERR_CONNECTION_FAILED = -2,
    /** Connection disconnected */
    MSPEECH_ERR_DISCONNECTED = -3,
    /** BLE GATT layer error */
    MSPEECH_ERR_GATT = -4,
    /** BLE characteristic not found */
    MSPEECH_ERR_CHARACTERISTIC_NOT_FOUND = -5,
    /** BLE service not found */
    MSPEECH_ERR_SERVICE_NOT_FOUND = -6,
    /** Data write failed */
    MSPEECH_ERR_WRITE_FAILED = -7,
    /** Notification subscription failed */
    MSPEECH_ERR_NOTIFY_FAILED = -8,
    /** Platform layer error (including local file I/O failures) */
    MSPEECH_ERR_PLATFORM = -11,
    /** Operation timed out (core thread did not respond within 2 seconds, etc.) */
    MSPEECH_ERR_TIMEOUT = -12,
    /** Invalid argument (null pointer, out of range, length mismatch, etc.) */
    MSPEECH_ERR_INVALID_PARAMETER = -13,
    /** Already scanning */
    MSPEECH_ERR_ALREADY_SCANNING = -14,
    /** Not currently scanning */
    MSPEECH_ERR_NOT_SCANNING = -15,
    /** Not initialized (not created / not started) */
    MSPEECH_ERR_NOT_INITIALIZED = -16,
    /** Invalid string (not UTF-8 or not NUL-terminated) */
    MSPEECH_ERR_STRING_ERROR = -17,
    /** Invalid handle (NULL or not returned by this library's create) */
    MSPEECH_ERR_INVALID_HANDLE = -20,
    /** Not started yet (start not called) */
    MSPEECH_ERR_NOT_STARTED = -21,
    /** Device key does not exist (unknown session identifier) */
    MSPEECH_ERR_DEVICE_KEY_NOT_FOUND = -22,
    /** Already initialized (duplicate initialization) */
    MSPEECH_ERR_ALREADY_INITIALIZED = -23,
    /** Caller buffer too small */
    MSPEECH_ERR_BUFFER_TOO_SMALL = -25,
    /** Device/protocol does not support this capability */
    MSPEECH_ERR_UNSUPPORTED = -26,
    /** Device not ready (session is not in Ready state) */
    MSPEECH_ERR_NOT_CONNECTED = -27,
    /** Busy (a previous asynchronous operation has not completed) */
    MSPEECH_ERR_BUSY = -28,
    /** Spark cloud authentication failed (including missing authentication context) */
    MSPEECH_ERR_AUTH_FAILED = -29,
    /**
     * Cloud request/response error (network, timeout, format);
     * mspeech-clipboard reuses this code to indicate a system call/platform operation failure (NSPasteboard operation / delivery pipeline failure).
     */
    MSPEECH_ERR_CLOUD_ERROR = -30,
    /** serial_no cannot be assembled (device information missing) */
    MSPEECH_ERR_DEVICE_INFO_UNAVAILABLE = -31,
    /** Audio playback device/output failure */
    MSPEECH_ERR_AUDIO_PLAYBACK = -32,
    /** Insufficient permissions (missing Accessibility/Input Monitoring/Screen Recording) */
    MSPEECH_ERR_PERMISSION_DENIED = -33,
    /** Unknown error (including FFI boundary panic fallback) */
    MSPEECH_ERR_UNKNOWN = -99
} mspeech_error_code;

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_ERRORS_H */
