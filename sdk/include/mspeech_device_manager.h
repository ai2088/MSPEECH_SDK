/**
 * @file mspeech_device_manager.h
 * @brief libmspeech_device_manager (mspeech-device-manager) C ABI: unified device manager.
 *
 * On create, this library resolves the `MSPEECH_SDK_DIR` environment variable (default `./sdk/lib/mspeech`,
 * with backward compatibility for the legacy `./python/dynamic_library` and `./dynamic_library`) and
 * dynamically loads libmspeech_ble / from the `macos`/`windows`/`linux` subdirectories,
 * libmspeech_usb / libmspeech_pcm / libmspeech_framework / libmspeech_usb_manager
 * together with five sibling libraries, exposing integrated interfaces for scanning, connection, handshake, property read/write, OTA, and more;
 * the business side only needs to hold this library's handle.
 *
 * Return values are uniformly int32 error codes: 0 for success, negative for failure (see mspeech_errors.h);
 * the failure reason can be read via mspeech_dm_last_error().
 *
 * Session identifier (key): for BLE sessions it is the device address string; for USB it is the receiver/sub-device identifier,
 * the exact value is provided by the callback's key parameter; do not assume a format yourself.
 *
 * Threading model: after create, a core thread and a dispatch thread are held internally; all interfaces may be called from any thread,
 * a single command waits at most 2 seconds (on timeout MSPEECH_ERR_TIMEOUT(-12)); callbacks are always triggered on the dispatch thread,
 * data/key pointers are valid only during the callback; destroy() may be called from within a callback (join is deferred internally).
 *
 * Typical flow:
 *   create(cfg, cb, user, &handle) -> start()
 *   -> callback 996/997 (USB device) or event code=3 (BLE connection) establishes a session
 *   -> callback fw action code 0x14 handshake succeeded / cb::DEVICE_INFO(1000) ready
 *   -> property read/write / refresh_device_info -> stop() -> destroy()
 */

#ifndef MSPEECH_DEVICE_MANAGER_H
#define MSPEECH_DEVICE_MANAGER_H

#include <stdint.h>

#include "mspeech_errors.h"

/* Callback codes reuse the framework's event/action/info codes, so its enum definitions are included;
 * this library does not export mspeech_framework_* symbols (the framework is loaded at runtime by this library). */
#include "mspeech_framework.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Opaque manager handle (created by mspeech_dm_create).
 */
typedef struct MSpeechDmHandle MSpeechDmHandle;

/**
 * @brief Unified event callback.
 * @param code Event code: framework event/action/info codes (mspeech_framework.h),
 *             or device manager extension codes (mspeech_dm_event_code).
 * @param data Payload pointer, valid only during this callback; NULL when there is no payload.
 *             For numeric codes it is an 8-byte little-endian int64; for JSON/info codes it is raw bytes.
 * @param size Payload size in bytes.
 * @param key Session identifier (NUL-terminated), valid only during this callback.
 * @param command_id Command id that can be correlated with a command receipt (recording start/stop / `MSPEECH_FRAMEWORK_ACTION_SET_FTP_TRANSFER`
 *                   / slave OTA), used to precisely correlate the receipt back to the session that issued the command;
 *                   `0` means no correlation (legacy protocol). Always 0 for all other events.
 * @param user The user_data passed in at creation time.
 */
typedef void (*MspeechDmCallback)(int32_t code, const uint8_t *data, int32_t size, const char *key,
                                  uint32_t command_id, void *user);

/**
 * @brief Device manager extension callback codes (sharing the same code space as framework codes).
 */
typedef enum mspeech_dm_event_code {
    /** USB link teardown (not currently raised by the implementation) */
    MSPEECH_DM_EVENT_USB_UNINIT = 994,
    /** USB receiver hot-plug (key is the receiver identifier) */
    MSPEECH_DM_EVENT_USB_HOTPLUG = 995,
    /** Single-link USB sub-device online */
    MSPEECH_DM_EVENT_DEVICE_SINGLE = 996,
    /** Multi-link USB sub-device online */
    MSPEECH_DM_EVENT_DEVICE_MULTI = 997,
    /** Recording channel reset (not currently raised by the implementation) */
    MSPEECH_DM_EVENT_RECORD_RESET = 998,
    /** USB link failure (not currently raised by the implementation) */
    MSPEECH_DM_EVENT_USB_FAIL = 999,
    /** Session ready / device info refresh notification; payload is an 8-byte little-endian value */
    MSPEECH_DM_EVENT_DEVICE_INFO = 1000,
    /** t1 sub-device hot-plug (key is the receiver identifier) */
    MSPEECH_DM_EVENT_DEVICE_HOTPLUG = 1001,
    /** Recorded PCM data; payload is audio frame bytes */
    MSPEECH_DM_EVENT_PCM_DATA = 1002,
    /** Raw link data (not currently emitted by the implementation) */
    MSPEECH_DM_EVENT_RAW_DATA = 1003,
    /** BLE device discovered (currently silently ignored, not emitted) */
    MSPEECH_DM_EVENT_BLE_FOUND = 1004,
    /** BLE data received (not currently emitted by the implementation) */
    MSPEECH_DM_EVENT_BLE_READ = 1005,
    /** BLE write completed (not currently emitted by the implementation) */
    MSPEECH_DM_EVENT_BLE_WRITE = 1006,
    /** BLE device removed (including end of the reconnect window) */
    MSPEECH_DM_EVENT_BLE_REMOVED = 1007,
    /** BLE connected (not currently emitted by the implementation) */
    MSPEECH_DM_EVENT_BLE_CONNECTED = 1008,
    /** Restart USB scan (not currently emitted by the implementation) */
    MSPEECH_DM_EVENT_RESTART_USB_SCAN = 1009,
    /** Sub-device disconnected (reported by the USB receiver); payload is JSON bytes */
    MSPEECH_DM_EVENT_DISCONNECT = 0x43
} mspeech_dm_event_code;

/**
 * @brief Device manager configuration (pass NULL to create to use defaults).
 */
typedef struct MspeechDmConfig {
    /** BLE device name whitelist, multiple entries separated by '|'; NULL means default (channel list). On Windows,
     * when both the external and channel lists are empty, no BLE devices are reported or auto-connected. */
    const char *device_names;
    /** Non-zero: scan only BLE devices already paired with the system (currently only effective on Windows). */
    int32_t paired_only;
    /** Non-zero: enables the USB link. */
    int32_t enable_usb;
    /** Non-zero: enables the BLE link. */
    int32_t enable_ble;
    /** USB scan interval (milliseconds); 0 means the default 5000ms. */
    uint32_t usb_scan_interval_ms;
    /** Flags: bit0 = auto_connect (enabled by default). */
    uint32_t flags;
} MspeechDmConfig;

/**
 * @brief Returns the ABI version number.
 * @return Always returns 2 (since ABI 2, callbacks carry `command_id`, and start/stop_record return a command_id).
 */
int32_t mspeech_dm_abi_version(void);

/**
 * @brief Returns build/channel info JSON (no handle required; can be called before create).
 *
 * Format:
 * ```json
 * {"channel":"mspeech","channel_name":"MSpeech","version":"0.1.0",
 *  "build_channel":"mspeech","build_version":"0.1.0",
 *  "usb":{"vendor_id":9344,"product_id":26264},
 *  "ble":{"device_names":[]},"overridden_by_env":false}
 * ```
 *
 * Channel and version are injected at build time via `MSPEECH_CHANNEL` / `MSPEECH_VERSION` (for channel differences see
 * `config/channels.json` at the repository root); they can be overridden at runtime with environment variables of the same name, in which case `channel`/`version`
 * hold the effective values while `build_*` keeps the compile-time values and `overridden_by_env` is true.
 *
 * @param out Output buffer; must not be NULL.
 * @param size Buffer size in bytes; if insufficient, returns MSPEECH_ERR_BUFFER_TOO_SMALL(-25).
 * @return 0 on success, otherwise an error code.
 */
int32_t mspeech_dm_build_info_json(char *out, uint32_t size);

/**
 * @brief Loads the five libraries and creates the manager.
 *
 * @param cfg Configuration; may be NULL (use default configuration).
 * @param cb Event callback; may be NULL.
 * @param user User context passed through to the callback; must remain valid until destroy.
 * @param out Output handle; set to NULL on failure.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) if out is NULL or the configuration is invalid;
 *         MSPEECH_ERR_NOT_INITIALIZED(-16) if a sibling library is missing or failed to load.
 */
int32_t mspeech_dm_create(const MspeechDmConfig *cfg, MspeechDmCallback cb, void *user,
                          MSpeechDmHandle **out);

/**
 * @brief Start: begins scanning and automatically connects/handshakes/authenticates/refreshes per configuration.
 *
 * May be called again after stop to re-enable.
 *
 * @return 0 on success; for negative error codes see the header conventions.
 */
int32_t mspeech_dm_start(MSpeechDmHandle *handle);

/**
 * @brief Stops scanning, disconnects all sessions, and clears caches (idempotent).
 *
 * The handle can still be started again; internal threads are shut down only on destroy.
 *
 * @return 0 on success; for negative error codes see the header conventions.
 */
int32_t mspeech_dm_stop(MSpeechDmHandle *handle);

/**
 * @brief Releases the handle (stops threads and frees memory).
 *
 * Single call: the same pointer must not be destroyed twice; may be called from within a dispatch-thread callback (join is deferred internally).
 *
 * @return 0 on success; MSPEECH_ERR_INVALID_HANDLE(-20) if the handle is NULL.
 */
int32_t mspeech_dm_destroy(MSpeechDmHandle *handle);

/**
 * @brief Actively connects the specified session (BLE reconnect / t2 sub-device via receiver / t1 sub-device triggers USB scan).
 * @param key Session identifier (NUL-terminated); must not be NULL.
 * @return 0 on success; MSPEECH_ERR_DEVICE_KEY_NOT_FOUND(-22) if the key is unknown.
 */
int32_t mspeech_dm_connect(MSpeechDmHandle *handle, const char *key);

/**
 * @brief Actively disconnect the specified session (does not remove the receiver pairing information).
 * @param key Session identifier (NUL-terminated), must not be NULL.
 * @return 0 on success; MSPEECH_ERR_DEVICE_KEY_NOT_FOUND(-22) if key is unknown.
 */
int32_t mspeech_dm_disconnect(MSpeechDmHandle *handle, const char *key);

/**
 * @brief Return the current number of sessions.
 * @return Number of sessions (>=0); see the header conventions for negative error codes.
 */
int32_t mspeech_dm_device_count(MSpeechDmHandle *handle);

/**
 * @brief Request a serialized refresh of session information (Ready sessions only; latest-wins when busy).
 * @param key Session identifier (NUL-terminated), must not be NULL.
 * @return 0 on success; MSPEECH_ERR_DEVICE_KEY_NOT_FOUND(-22) if key is unknown;
 *         MSPEECH_ERR_NOT_CONNECTED(-27) if the session is not ready.
 */
int32_t mspeech_dm_refresh_device_info(MSpeechDmHandle *handle, const char *key);

/**
 * @brief Read the snapshot JSON of the specified session.
 * @param key Session identifier (NUL-terminated), must not be NULL.
 * @param buf Output buffer (UTF-8 JSON + NUL).
 * @param len Buffer size in bytes.
 * @return 0 on success; MSPEECH_ERR_DEVICE_KEY_NOT_FOUND(-22) if key is unknown;
 *         MSPEECH_ERR_NOT_CONNECTED(-27) if the session is not ready;
 *         MSPEECH_ERR_BUFFER_TOO_SMALL(-25) if the buffer is too small.
 */
int32_t mspeech_dm_get_device_info_json(MSpeechDmHandle *handle, const char *key, char *buf,
                                        int32_t len);

/**
 * @brief Read the snapshot JSON of all sessions (`{key: snapshot}`).
 * @param buf Output buffer (UTF-8 JSON + NUL).
 * @param len Buffer size in bytes.
 * @return 0 on success; MSPEECH_ERR_BUFFER_TOO_SMALL(-25) if the buffer is too small.
 */
int32_t mspeech_dm_list_devices_json(MSpeechDmHandle *handle, char *buf, int32_t len);

/**
 * @brief Process-wide snapshot JSON of all devices `{key: {product_no?, mac?}}` (no handle).
 *
 * Cross-library reads: written when a device session is cached to product_no/mac, removed when the session is removed;
 * used by the cloud capability libraries (voice/translator) to compose serial_no.
 * @param buf Output buffer (NUL-terminated UTF-8).
 * @param len Buffer size in bytes; returns MSPEECH_ERR_BUFFER_TOO_SMALL(-25) if insufficient.
 */
int32_t mspeech_dm_get_all_devices_json(char *buf, int32_t len);

/**
 * @brief Read the cached custom key response JSON (11-byte array).
 * @param key Session identifier (NUL-terminated), must not be NULL.
 * @param index Key index.
 * @param buf Output buffer.
 * @param len Buffer size in bytes.
 * @return 0 on success; MSPEECH_ERR_DEVICE_KEY_NOT_FOUND(-22) if key is unknown or the cache is missing;
 *         MSPEECH_ERR_BUFFER_TOO_SMALL(-25) if the buffer is too small.
 */
int32_t mspeech_dm_get_custom_key(MSpeechDmHandle *handle, const char *key, uint8_t index,
                                  char *buf, int32_t len);

/**
 * @brief Read the most recent error text (UTF-8, NUL-terminated).
 * @param out Output buffer; must not be NULL when size > 0.
 * @param size Buffer size in bytes.
 * @return Number of bytes written (excluding the terminating NUL).
 */
int32_t mspeech_dm_last_error(char *out, uint32_t size);

/* ============================ Integer property reads ============================ */
/* The following interfaces read cached integer properties: returns MSPEECH_ERR_NOT_CONNECTED(-27) if not ready,
 * and MSPEECH_ERR_DEVICE_KEY_NOT_FOUND(-22) if the field is missing. */

/** @brief Read the battery level. */
int32_t mspeech_dm_get_battery(MSpeechDmHandle *handle, const char *key, int64_t *out);
/** @brief Read the DPI. */
int32_t mspeech_dm_get_dpi(MSpeechDmHandle *handle, const char *key, int64_t *out);
/** @brief Read the report rate. */
int32_t mspeech_dm_get_polling_rate(MSpeechDmHandle *handle, const char *key, int64_t *out);
/** @brief Read the work mode. */
int32_t mspeech_dm_get_work_mode(MSpeechDmHandle *handle, const char *key, int64_t *out);

/**
 * @brief Actively query the work mode (sync the cache after 1035/1042 switches between presenter and mouse).
 *
 * The response updates the device snapshot via `INFO_MOUSE_WORK_MODE`; does not block waiting for the result.
 */
int32_t mspeech_dm_request_work_mode(MSpeechDmHandle *handle, const char *key);
/** @brief Read the page-turning mode. */
int32_t mspeech_dm_get_flip_page(MSpeechDmHandle *handle, const char *key, int64_t *out);
/** @brief Read the laser mode. */
int32_t mspeech_dm_get_laser_mode(MSpeechDmHandle *handle, const char *key, int64_t *out);
/** @brief Read the LED brightness. */
int32_t mspeech_dm_get_led_intensity(MSpeechDmHandle *handle, const char *key, int64_t *out);
/** @brief Read the touchpad sensitivity. */
int32_t mspeech_dm_get_touchpad_sensitivity(MSpeechDmHandle *handle, const char *key, int64_t *out);

/* ============================ u32 property setters ============================ */

/** @brief Set DPI. */
int32_t mspeech_dm_set_dpi(MSpeechDmHandle *handle, const char *key, uint32_t value);
/** @brief Set the report rate. */
int32_t mspeech_dm_set_polling_rate(MSpeechDmHandle *handle, const char *key, uint32_t value);
/** @brief Set the sleep timeout. */
int32_t mspeech_dm_set_sleep_time(MSpeechDmHandle *handle, const char *key, uint32_t value);
/** @brief Set the page-turning mode. */
int32_t mspeech_dm_set_flip_page(MSpeechDmHandle *handle, const char *key, uint32_t value);
/** @brief Set the laser mode. */
int32_t mspeech_dm_set_laser_mode(MSpeechDmHandle *handle, const char *key, uint32_t value);
/** @brief Set the scroll wheel mode. */
int32_t mspeech_dm_set_wheel_mode(MSpeechDmHandle *handle, const char *key, uint32_t value);
/** @brief Set the touchpad sensitivity. */
int32_t mspeech_dm_set_touchpad_sensitivity(MSpeechDmHandle *handle, const char *key,
                                            uint32_t value);
/** @brief Set the UTC timestamp. */
int32_t mspeech_dm_set_utc_timestamp(MSpeechDmHandle *handle, const char *key, uint32_t value);

/* ============================ (index, value) property setters ============================ */

/** @brief Set the LED brightness. */
int32_t mspeech_dm_set_led_intensity(MSpeechDmHandle *handle, const char *key, uint8_t index,
                                     uint8_t value);
/** @brief Set the RGB backlight parameters. */
int32_t mspeech_dm_set_rgb_backlight_param(MSpeechDmHandle *handle, const char *key, uint8_t index,
                                           uint8_t value);

/* ============================ Composite-parameter commands ============================ */

/**
 * @brief Set the LED RGB.
 * @param key Session identifier (NUL-terminated); must not be NULL.
 * @param led_type Lighting effect type.
 * @param duration Interval period for each color.
 * @param data RGB data; must not be NULL when size > 0.
 * @param size Number of data bytes.
 */
int32_t mspeech_dm_set_led_rgb(MSpeechDmHandle *handle, const char *key, uint8_t led_type,
                               uint32_t duration, const uint8_t *data, uint32_t size);

/**
 * @brief Set a custom key.
 * @param key Session identifier (NUL-terminated); must not be NULL.
 * @param custom_type 1 standard key / 2 custom key.
 * @param key_index Key index.
 * @param key_type 0 normal key / 1 consume key.
 * @param data Key protocol data; must not be NULL when size > 0.
 * @param size Number of data bytes.
 */
int32_t mspeech_dm_set_custom_key(MSpeechDmHandle *handle, const char *key, uint8_t custom_type,
                                  uint8_t key_index, uint8_t key_type, const uint8_t *data,
                                  uint32_t size);

/**
 * @brief Write the device MAC (ASCII hex string, validated on the core side).
 * @param key Session identifier (NUL-terminated); must not be NULL.
 * @param mac MAC string (NUL-terminated); must not be NULL.
 */
int32_t mspeech_dm_write_device_mac(MSpeechDmHandle *handle, const char *key, const char *mac);

/* ============================ Agent / task screen (TK10 v0.4.4) ============================ */

/**
 * @brief Set Agent mode (0x05 key 0x2D).
 * @param key Session identifier (NUL-terminated), must not be NULL.
 * @param index Agent platform index (0 normal / 1 codex / 2 claude / 3 opencode / 10 Qwen / 11 WorkBuddy / 12 Doubao).
 * @param model_name Model name (NUL-terminated UTF-8); the framework converts it to UTF-16LE internally, must not be NULL.
 */
int32_t mspeech_dm_set_agent_mode(MSpeechDmHandle *handle, const char *key, uint8_t index,
                                  const char *model_name);

/** @brief Query Agent mode (0x06 key 0x2D; the success result is delivered via the info 0x30 callback). */
int32_t mspeech_dm_get_agent_mode(MSpeechDmHandle *handle, const char *key);

/** @brief Clear the task screen (0x05 key 0x2E Type 0x00). */
int32_t mspeech_dm_set_task_status_clear(MSpeechDmHandle *handle, const char *key);

/**
 * @brief Report a full snapshot of the task screen (0x05 key 0x2E Type 0x01).
 * @param overflow Overflow count.
 * @param tasks Task array, 5 bytes per entry [state, token(little-endian u32)]; must not be NULL when count > 0.
 * @param count Number of tasks; at most 12 entries are used.
 */
int32_t mspeech_dm_set_task_status_snapshot(MSpeechDmHandle *handle, const char *key,
                                            uint16_t overflow, const uint8_t *tasks,
                                            uint32_t count);

/** @brief Update the status of a single task (0x05 key 0x2E Type 0x02). */
int32_t mspeech_dm_set_task_status_state_set(MSpeechDmHandle *handle, const char *key,
                                             uint32_t token, uint8_t state);

/* ============================ Recording / OTA ============================ */

/**
 * @brief Start recording (audio is reported via MSPEECH_DM_EVENT_PCM_DATA(1002)).
 * @return `>= 1` command_id of this command (corresponds to the command_id in the callback);
 *         `0` legacy protocol (cannot be correlated); `< 0` error code.
 */
int32_t mspeech_dm_start_record(MSpeechDmHandle *handle, const char *key);
/**
 * @brief Stop recording.
 * @return Same semantics as mspeech_dm_start_record.
 */
int32_t mspeech_dm_stop_record(MSpeechDmHandle *handle, const char *key);
/** @brief End device OTA (the value is determined by the core based on the result). */
int32_t mspeech_dm_end_ota(MSpeechDmHandle *handle, const char *key);
/**
 * @brief Set the number of unsynchronized files on the device.
 * @param count File count (u32).
 * @return 0 on success; the result is reported asynchronously via callback code 0x9E (value = err_code).
 */
int32_t mspeech_dm_set_unsynced_file_count(MSpeechDmHandle *handle, const char *key, uint32_t count);
/** @brief End receiver OTA. */
int32_t mspeech_dm_end_receiver_ota(MSpeechDmHandle *handle, const char *key);

/**
 * @brief Read the firmware file and start device OTA (the version is parsed from the file name).
 * @param path Firmware file path (NUL-terminated), must not be NULL.
 */
int32_t mspeech_dm_start_ota(MSpeechDmHandle *handle, const char *key, const char *path);

/**
 * @brief Read the firmware file and start receiver OTA (version parsed from the file name).
 * @param path Firmware file path (NUL-terminated), must not be NULL.
 */
int32_t mspeech_dm_start_receiver_ota(MSpeechDmHandle *handle, const char *key, const char *path);

/* ============================ Multi-link receiver operations ============================ */

/**
 * @brief t2 receiver broadcasts a scan for sub-devices (mac6 is a reserved parameter).
 * @param mac6 6-byte reserved value, must not be NULL.
 * @param timer_ms Scan duration (milliseconds).
 * @param rssi Scan distance threshold (dB).
 */
int32_t mspeech_dm_scan_dongle_device(MSpeechDmHandle *handle, const char *key, const uint8_t *mac6,
                                      uint32_t timer_ms, uint8_t rssi);

/**
 * @brief t2 receiver connects to the specified sub-device.
 * @param mac6 Sub-device MAC, 6 bytes, must not be NULL.
 */
int32_t mspeech_dm_connect_dongle_device(MSpeechDmHandle *handle, const char *key,
                                         const uint8_t *mac6);

/**
 * @brief t2 receiver removes the specified sub-device.
 * @param mac6 Sub-device MAC, 6 bytes, must not be NULL.
 */
int32_t mspeech_dm_remove_dongle_device(MSpeechDmHandle *handle, const char *key,
                                        const uint8_t *mac6);

/**
 * @brief t2 receiver queries paired/connected sub-devices (results replayed via the CONNECTED event).
 */
int32_t mspeech_dm_request_connected_devices(MSpeechDmHandle *handle, const char *key);

/**
 * @brief t2 receiver clears all pairing information in one call (passes through usb_manager `RESET_DEVICE`).
 *
 * Unlike calling `mspeech_dm_remove_dongle_device` one by one, this API does not depend on the sub-device mac:
 * the receiver unpairs all paired devices (including devices that are currently offline and not in the device list). After a successful call,
 * the receiver's sub-sessions are cleared locally immediately, without waiting for the receiver to report DISCONNECT.
 *
 * @param key Receiver session identifier (NUL-terminated); must be a multi-link (t2) receiver; must not be NULL.
 */
int32_t mspeech_dm_reset_dongle_device(MSpeechDmHandle *handle, const char *key);

/* ============================ Quick transfer (FTP hotspot / WiFi credentials) ============================ */

/**
 * @brief Notify the device to enable/disable the FTP hotspot (for quick file transfer).
 *
 * Dispatched only to the device protocol framework of Ready sessions; on t1/t3 receivers the command to the receiver itself returns
 * MSPEECH_ERR_UNSUPPORTED(-26).
 *
 * @param handle Handle created by mspeech_dm_create, must not be NULL.
 * @param key Session identifier (NUL-terminated), must not be NULL.
 * @param enable 0 to disable / 1 to enable; any other value returns MSPEECH_ERR_INVALID_PARAMETER(-13).
 * @return 0 on success; MSPEECH_ERR_INVALID_HANDLE(-20) invalid handle;
 *         MSPEECH_ERR_INVALID_PARAMETER(-13) invalid parameter;
 *         MSPEECH_ERR_DEVICE_KEY_NOT_FOUND(-22) unknown key;
 *         MSPEECH_ERR_UNSUPPORTED(-26) unsupported session type (e.g., the receiver itself);
 *         MSPEECH_ERR_NOT_CONNECTED(-27) session not ready.
 */
int32_t mspeech_dm_set_ftp_transfer(MSpeechDmHandle *handle, const char *key, int32_t enable);

/**
 * @brief Notify the device to enable/disable the FTP hotspot and return the command_id of this 0x9C command.
 *
 * Same dispatch semantics as mspeech_dm_set_ftp_transfer; the host can pass the returned id to
 * mspeech_transfer_notify_device_action_correlated() to reject late ACKs from other sessions.
 *
 * @param handle Handle created by mspeech_dm_create, must not be NULL.
 * @param key Session identifier (NUL-terminated), must not be NULL.
 * @param enable 0 to disable / 1 to enable.
 * @return > 0 this command_id; 0 legacy protocol/no correlation; negative values are error codes (same as
 *         mspeech_dm_set_ftp_transfer).
 */
int32_t mspeech_dm_set_ftp_transfer_with_id(MSpeechDmHandle *handle, const char *key,
                                            int32_t enable);

/**
 * @brief Query the number of files not yet synced by the device's quick transfer feature.
 *
 * The command is dispatched asynchronously; the result is exposed via the `mspeech_dm_get_device_info_json()` snapshot field
 * `unsynced_file_count`, and is also raised as framework action 0x9D.
 *
 * @param handle Handle created by mspeech_dm_create, must not be NULL.
 * @param key Session identifier (NUL-terminated), must not be NULL.
 * @return 0 submitted; MSPEECH_ERR_INVALID_HANDLE(-20) invalid handle;
 *         MSPEECH_ERR_INVALID_PARAMETER(-13) invalid parameter;
 *         MSPEECH_ERR_DEVICE_KEY_NOT_FOUND(-22) unknown key;
 *         MSPEECH_ERR_UNSUPPORTED(-26) unsupported session type (e.g., the receiver itself);
 *         MSPEECH_ERR_NOT_CONNECTED(-27) session not ready.
 */
int32_t mspeech_dm_get_unsynced_file_count(MSpeechDmHandle *handle, const char *key);

/**
 * @brief Read the device WiFi credentials (SSID and password are written to separate caller buffers).
 *
 * The credentials are computed locally by the framework, not returned by the device; both SSID and password are UTF-8 with a trailing NUL.
 * Both buffers are validated for capacity as a whole before any write: if either one cannot fit the data (including the trailing NUL), the function returns
 * MSPEECH_ERR_BUFFER_TOO_SMALL(-25), and **neither buffer is written**.
 *
 * @param handle Handle created by mspeech_dm_create, must not be NULL.
 * @param key Session identifier (NUL-terminated), must not be NULL.
 * @param out_ssid SSID output buffer; must not be NULL when ssid_len > 0.
 * @param ssid_len Size of the SSID buffer in bytes (including the trailing NUL); 0 returns -25.
 * @param out_pwd Password output buffer; must not be NULL when pwd_len > 0.
 * @param pwd_len Size of the password buffer in bytes (including the trailing NUL); 0 returns -25.
 * @return 0 on success; MSPEECH_ERR_INVALID_HANDLE(-20) invalid handle;
 *         MSPEECH_ERR_INVALID_PARAMETER(-13) invalid parameter (NULL key/negative length/
 *         NULL buffer but a nonzero capacity was declared);
 *         MSPEECH_ERR_DEVICE_KEY_NOT_FOUND(-22) unknown key;
 *         MSPEECH_ERR_BUFFER_TOO_SMALL(-25) either buffer is too small (no writes performed);
 *         MSPEECH_ERR_UNSUPPORTED(-26) unsupported session type (e.g., the receiver itself) or credentials unavailable;
 *         MSPEECH_ERR_NOT_CONNECTED(-27) session not ready; framework-internal errors such as device timeouts are also folded into -26.
 */
int32_t mspeech_dm_get_wifi_credentials(MSpeechDmHandle *handle, const char *key, char *out_ssid,
                                        int32_t ssid_len, char *out_pwd, int32_t pwd_len);

int32_t mspeech_dm_request_slave_versions(MSpeechDmHandle *handle, const char *key);
int32_t mspeech_dm_slave_ota_command(MSpeechDmHandle *handle, const char *key, uint8_t phase, const uint8_t *target6, const uint8_t *data, uint32_t size);
/* Release the slave OTA in-flight flag (called by the host after start ACK failure/timeout); no device frame is sent. */
int32_t mspeech_dm_abort_slave_ota(MSpeechDmHandle *handle, const char *key);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_DEVICE_MANAGER_H */
