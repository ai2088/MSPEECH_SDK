/**
 * @file mspeech_framework.h
 * @brief libmspeech_framework (mspeech-framework) C ABI: device protocol session (handshake,
 *        authentication, property read/write, OTA, key/event reporting).
 *
 * Return values are uniformly int32 error codes: 0 for success, negative for failure (see mspeech_errors.h);
 * the failure reason can be read via mspeech_framework_last_error().
 *
 * Threading model: each handle internally owns a core thread (protocol state machine) and a dispatch thread (callback delivery).
 *   - All mspeech_framework_* interfaces can be called from any thread (internally serialized to the core thread via a channel,
 *     a single command waits at most 2 seconds; on timeout MSPEECH_ERR_TIMEOUT(-12) is returned);
 *   - Callbacks are always triggered on the dispatch thread; exceptions must not cross the C boundary from within callbacks; callbacks may call
 *     mspeech_framework_destroy()/close() (internally defers join, so it will not self-deadlock);
 *   - The data of event/action callbacks is an 8-byte little-endian int64; for correlated action (recording start/stop/
 *     0x9C/slave OTA) it is 12 bytes = value(8) + command_id(4); the info callback data is
 *     raw bytes; the audio callback data is an encoded audio frame. All pointers are valid only during the current callback.
 *
 * Typical flow:
 *   create(config, &handle) -> append_data(rx) / handshake()
 *   -> event(0x03)/action(0x14) callbacks reveal the connection and handshake result; state() queries the session state
 *   -> property read/write commands -> destroy(handle)
 */

#ifndef MSPEECH_FRAMEWORK_H
#define MSPEECH_FRAMEWORK_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Opaque session handle (created by mspeech_framework_create).
 */
typedef struct MSpeechFrameworkHandle MSpeechFrameworkHandle;

/**
 * @brief Event / action / info callback.
 * @param code Event code; see mspeech_framework_event_type / action_type / info_type for values.
 * @param data Payload pointer, valid only during the current callback; NULL when there is no payload.
 * @param size Payload size in bytes; 0 when there is no payload.
 * @param user The user_data passed in at creation.
 */
typedef void (*MspeechFrameworkCallback)(int32_t code, const uint8_t *data, int32_t size,
                                         void *user);

/**
 * @brief Audio data callback.
 * @param audio_type Audio encoding type: 1 PCM / 2 ICO / 3 Opus.
 * @param channel Channel number.
 * @param data Audio payload, valid only during the current callback.
 * @param size Payload size in bytes.
 * @param user The user_data passed in at creation.
 */
typedef void (*MspeechFrameworkAudioCallback)(int32_t audio_type, int32_t channel,
                                              const uint8_t *data, int32_t size, void *user);

/**
 * @brief Callback for writing data to the device (the upper layer hands the data to the actual link, e.g. the USB/BLE write interface).
 * @param data Data to write, valid only during the current callback.
 * @param size Data size in bytes.
 * @param user The user_data passed in at creation.
 * @return Ignored (the current implementation does not use the return value).
 */
typedef int32_t (*MspeechFrameworkWriteCallback)(const uint8_t *data, int32_t size, void *user);

/**
 * @brief Session creation configuration.
 *
 * All callbacks are optional (NULL means that callback type is not reported); user_data must remain valid until destroy.
 */
typedef struct MspeechFrameworkConfig {
    /** Device MAC (human-readable hexadecimal string); NULL means empty. */
    const char *mac;
    /** Known protocol type; -1 means auto-detect. */
    int32_t known_protocol_type;
    /** User context passed through to callbacks. */
    void *user_data;
    /** Write-data callback (required; otherwise the session cannot send any data). */
    MspeechFrameworkWriteCallback write_cb;
    /** Event callback. */
    MspeechFrameworkCallback event_cb;
    /** Action/command feedback callback. */
    MspeechFrameworkCallback action_cb;
    /** Extended information callback. */
    MspeechFrameworkCallback info_cb;
    /** Audio data callback. */
    MspeechFrameworkAudioCallback audio_cb;
} MspeechFrameworkConfig;

/**
 * @brief Session state (return value of mspeech_framework_state).
 */
typedef enum mspeech_framework_session_state {
    /** Idle (handshake not yet performed) */
    MSPEECH_FRAMEWORK_STATE_IDLE = 0,
    /** Detecting protocol */
    MSPEECH_FRAMEWORK_STATE_PROBING = 1,
    /** Authenticating */
    MSPEECH_FRAMEWORK_STATE_AUTHENTICATING = 2,
    /** Handshaking */
    MSPEECH_FRAMEWORK_STATE_HANDSHAKING = 3,
    /** Ready (can send and receive properties/commands) */
    MSPEECH_FRAMEWORK_STATE_READY = 4,
    /** Protocol not supported */
    MSPEECH_FRAMEWORK_STATE_UNSUPPORTED = 5,
    /** Session failed */
    MSPEECH_FRAMEWORK_STATE_FAILED = 6
} mspeech_framework_session_state;

/**
 * @brief Device event code (code of event_cb). data is an 8-byte little-endian int64.
 */
typedef enum mspeech_framework_event_type {
    /** Device left */
    MSPEECH_FRAMEWORK_EVENT_LEFT = 0x01,
    /** Device arrived */
    MSPEECH_FRAMEWORK_EVENT_ARRIVED = 0x02,
    /** BLE connected */
    MSPEECH_FRAMEWORK_EVENT_BLE_CONNECTED = 0x03,
    /** BLE disconnected */
    MSPEECH_FRAMEWORK_EVENT_BLE_DISCONNECTED = 0x04,
    /** sincheck event */
    MSPEECH_FRAMEWORK_EVENT_SINCHECK = 0x05,
    /** Button pressed (value is the button index) */
    MSPEECH_FRAMEWORK_EVENT_KEY_DOWN = 0x06,
    /** Button released (value is the button index) */
    MSPEECH_FRAMEWORK_EVENT_KEY_UP = 0x07,
    /** Laser mode changed */
    MSPEECH_FRAMEWORK_EVENT_LASER = 0x08,
    /** agent button event (long event Type 4) */
    MSPEECH_FRAMEWORK_EVENT_AGENT_KEY = 0x09
} mspeech_framework_event_type;

/**
 * @brief Command feedback code (the code of action_cb). data is an 8-byte little-endian int64.
 */
typedef enum mspeech_framework_action_type {
    /** Battery level */
    MSPEECH_FRAMEWORK_ACTION_BATTERY = 0x11,
    /** Read report rate/DPI type feedback (legacy numbering) */
    MSPEECH_FRAMEWORK_ACTION_DPI = 0x12,
    /** Set DPI feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_DPI = 0x13,
    /** Handshake result (1 success / 0 failure) */
    MSPEECH_FRAMEWORK_ACTION_HANDSHAKE = 0x14,
    /** Start recording feedback */
    MSPEECH_FRAMEWORK_ACTION_START_RECORD = 0x15,
    /** Stop recording feedback */
    MSPEECH_FRAMEWORK_ACTION_STOP_RECORD = 0x16,
    /** Authentication result (1 success / 0 failure) */
    MSPEECH_FRAMEWORK_ACTION_AUTHENTICATION = 0x17,
    /** Set LED RGB feedback */
    MSPEECH_FRAMEWORK_ACTION_LED_RGB = 0x18,
    /** Vibration setting feedback */
    MSPEECH_FRAMEWORK_ACTION_VIBRATION = 0x19,
    /** Custom key feedback */
    MSPEECH_FRAMEWORK_ACTION_CUSTOM_KEY = 0x1A,
    /** sincheck feedback */
    MSPEECH_FRAMEWORK_ACTION_SINCHECK = 0x1B,
    /** Start OTA feedback */
    MSPEECH_FRAMEWORK_ACTION_START_OTA = 0x1C,
    /** OTA data update feedback */
    MSPEECH_FRAMEWORK_ACTION_UPDATE_OTA = 0x1D,
    /** End OTA feedback */
    MSPEECH_FRAMEWORK_ACTION_END_OTA = 0x1E,
    /** Set report rate feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_POLLING_RATE = 0x1F,
    /** Read report rate feedback */
    MSPEECH_FRAMEWORK_ACTION_GET_POLLING_RATE = 0x40,
    /** Set LED brightness feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_LED_INTENSITY = 0x41,
    /** Set RGB backlight parameters feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_RGB_BACKLIGHT_PARAM = 0x42,
    /** Set laser mode feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_LASER = 0x43,
    /** Set scroll wheel mode feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_WHEEL = 0x44,
    /** Read scroll wheel mode feedback */
    MSPEECH_FRAMEWORK_ACTION_GET_WHEEL = 0x45,
    /** Play notification sound feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_PLAYER_PLAY = 0x46,
    /** Set playback volume feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_PLAYER_VOLUME = 0x47,
    /** Set heart rate/heartbeat interval feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_HEART_RATE_TIME = 0x48,
    /** Set keyboard custom RGB feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_KEYBOARD_CUSTOM_RGB = 0x49,
    /** Set page-turning mode feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_FLIP_PAGE = 0x4A,
    /** Set adaptive modulation feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_ADAPTIVE_MODULATION = 0x50,
    /** Read adaptive modulation feedback */
    MSPEECH_FRAMEWORK_ACTION_GET_ADAPTIVE_MODULATION = 0x51,
    /** Read touchpad sensitivity feedback */
    MSPEECH_FRAMEWORK_ACTION_TOUCHPAD_SENSITIVITY = 0x52,
    /** Set touchpad sensitivity feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_TOUCHPAD_SENSITIVITY = 0x53,
    /** OTA progress (0..100) */
    MSPEECH_FRAMEWORK_ACTION_OTA_PROGRESSBAR = 0x99,
    /** Write device MAC feedback */
    MSPEECH_FRAMEWORK_ACTION_WRITE_DEVICE_MACADDR = 0x9A,
    /** Set UTC timestamp feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_UTC_TIMESTAMP = 0x9B,
    /** Set FTP transfer enable feedback */
    MSPEECH_FRAMEWORK_ACTION_SET_FTP_TRANSFER = 0x9C,
    /** Read unsynced file count feedback */
    MSPEECH_FRAMEWORK_ACTION_GET_UNSYNCED_FILE_COUNT = 0x9D
} mspeech_framework_action_type;

/**
 * @brief Extended information code (the code of info_cb). data holds raw bytes (length is given by size).
 */
typedef enum mspeech_framework_info_type {
    /** Device version */
    MSPEECH_FRAMEWORK_INFO_DEVICE_VERSION = 0x21,
    /** Device MAC address */
    MSPEECH_FRAMEWORK_INFO_DEVICE_MACADDR = 0x22,
    /** Dongle version */
    MSPEECH_FRAMEWORK_INFO_DONGLE_VERSION = 0x23,
    /** Dongle MAC address */
    MSPEECH_FRAMEWORK_INFO_DONGLE_MACADDR = 0x24,
    /** Device product series number */
    MSPEECH_FRAMEWORK_INFO_DEVICE_PRODUCTNO = 0x25,
    /** Protocol version */
    MSPEECH_FRAMEWORK_INFO_PROTOCOL_VERSION = 0x26,
    /** Dongle product series number */
    MSPEECH_FRAMEWORK_INFO_DONGLE_PRODUCTNO = 0x27,
    /** Theme */
    MSPEECH_FRAMEWORK_INFO_MOUSE_THEME = 0x28,
    /** Page-turning mode */
    MSPEECH_FRAMEWORK_INFO_MOUSE_FLIP_PAGE = 0x29,
    /** Subtitle on-screen status */
    MSPEECH_FRAMEWORK_INFO_MOUSE_SUBTITLE_STATUS = 0x2A,
    /** Working mode (mouse/laser pointer) */
    MSPEECH_FRAMEWORK_INFO_MOUSE_WORK_MODE = 0x2B,
    /** Custom key parameters */
    MSPEECH_FRAMEWORK_INFO_MOUSE_CUSTOM_KEY = 0x2C,
    /** Connection type */
    MSPEECH_FRAMEWORK_INFO_MOUSE_CONNECTION_TYPE = 0x2D,
    /** LED brightness */
    MSPEECH_FRAMEWORK_INFO_GET_LED_INTENSITY = 0x2E,
    /** RGB backlight parameters */
    MSPEECH_FRAMEWORK_INFO_GET_RGB_BACKLIGHT_PARAM = 0x2F,
    /** agent mode */
    MSPEECH_FRAMEWORK_INFO_AGENT_MODE = 0x30,
    /** wheel mode */
    MSPEECH_FRAMEWORK_INFO_GET_WHEEL = 0x50
} mspeech_framework_info_type;

/* ============================ Lifecycle ============================ */

/**
 * @brief Returns the ABI version number.
 * @return Always returns 1.
 */
int32_t mspeech_framework_abi_version(void);

/**
 * @brief Creates a session (starts the core thread and the dispatch thread).
 *
 * @param config Configuration; must not be NULL (write_cb within it is required).
 * @param out_handle Output handle; set to NULL on failure.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) if a parameter is NULL;
 *         MSPEECH_ERR_STRING_ERROR(-17) if mac is not valid UTF-8.
 */
int32_t mspeech_framework_create(const MspeechFrameworkConfig *config,
                                 MSpeechFrameworkHandle **out_handle);

/**
 * @brief Destroys the session handle (stops threads and frees memory).
 *
 * Single call: the same pointer must not be destroyed twice; may be called from within a dispatch-thread callback (join is deferred internally).
 *
 * @param handle Handle returned by create.
 * @return 0 on success; MSPEECH_ERR_INVALID_HANDLE(-20) if handle is NULL.
 */
int32_t mspeech_framework_destroy(MSpeechFrameworkHandle *handle);

/**
 * @brief Requests the core thread to stop (idempotent); the handle can still be destroyed afterwards.
 * @param handle Handle returned by create.
 * @return 0 on success (repeated calls also return 0); MSPEECH_ERR_INVALID_HANDLE(-20) if handle is NULL;
 *         MSPEECH_ERR_NOT_INITIALIZED(-16) if the session has been destroyed.
 */
int32_t mspeech_framework_close(MSpeechFrameworkHandle *handle);

/* ============================ Data and Handshake ============================ */

/**
 * @brief Appends a chunk of received data from the link (framing/parsing is handled internally).
 *
 * The first append_data also triggers the handshake, so callers usually do not need to call handshake() separately.
 *
 * @param handle Handle returned by create.
 * @param data Received data; must not be NULL when size > 0.
 * @param size Data length in bytes.
 * @return 0 if queued; MSPEECH_ERR_INVALID_HANDLE(-20);
 *         MSPEECH_ERR_INVALID_PARAMETER(-13) if data is NULL;
 *         MSPEECH_ERR_DISCONNECTED(-3) if the core thread has exited.
 */
int32_t mspeech_framework_append_data(MSpeechFrameworkHandle *handle, const uint8_t *data,
                                      uint32_t size);

/**
 * @brief Initiates the handshake explicitly (idempotent).
 *
 * Repeated calls while probing is in progress do not restart probing; calling again after a failed handshake forces protocol re-probing
 * (the recovery path for a device that has just powered on and is not yet ready). If probing receives ERR_UNKNOW, retries automatically 2 times at 2s intervals.
 *
 * @param handle Handle returned by create.
 * @return 0 if queued; error codes are the same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_handshake(MSpeechFrameworkHandle *handle);

/**
 * @brief Queries the current session state (blocks for at most 2 seconds).
 * @param handle Handle returned by create.
 * @return A mspeech_framework_session_state value; MSPEECH_ERR_TIMEOUT(-12) on timeout;
 *         other error codes are the same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_state(MSpeechFrameworkHandle *handle);

/**
 * @brief Reads the most recent error text (UTF-8, NUL-terminated).
 * @param out Output buffer; must not be NULL when size > 0.
 * @param size Buffer size in bytes.
 * @return Number of bytes written (excluding the terminating NUL).
 */
int32_t mspeech_framework_last_error(char *out, uint32_t size);

/* ============================ OTA ============================ */

/**
 * @brief Start OTA.
 * @param handle Handle returned by create.
 * @param session 16-byte OTA session key, must not be NULL.
 * @param session_size Must be 16.
 * @param firmware Firmware package, may be NULL (when firmware_size is 0).
 * @param firmware_size Firmware size in bytes.
 * @return 0 submitted; MSPEECH_ERR_INVALID_PARAMETER(-13) length mismatch; other error codes as above.
 */
int32_t mspeech_framework_start_ota(MSpeechFrameworkHandle *handle, const uint8_t *session,
                                    uint32_t session_size, const uint8_t *firmware,
                                    uint32_t firmware_size);

/**
 * @brief Submit a 32-byte OTA data chunk.
 * @param data 32-byte data, must not be NULL.
 * @param size Must be 32.
 * @return 0 submitted; MSPEECH_ERR_INVALID_PARAMETER(-13) length mismatch; other error codes as above.
 */
int32_t mspeech_framework_update_ota_data(MSpeechFrameworkHandle *handle, const uint8_t *data,
                                          uint32_t size);

/**
 * @brief Finish OTA.
 * @param value 1 indicates successful completion, any other value indicates failure.
 * @return 0 submitted; error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_end_ota(MSpeechFrameworkHandle *handle, uint8_t value);

/* ============================ Extension Capabilities ============================ */

/**
 * @brief Read the Wi-Fi credentials reported by the device.
 * @param handle Handle returned by create.
 * @param ssid SSID output buffer (UTF-8 + NUL).
 * @param ssid_size SSID buffer size in bytes (must be greater than the text length).
 * @param password Password output buffer (UTF-8 + NUL).
 * @param password_size Password buffer size in bytes.
 * @return 0 on success; MSPEECH_ERR_BUFFER_TOO_SMALL(-25) buffer too small;
 *         MSPEECH_ERR_NOT_INITIALIZED(-16) no credentials; MSPEECH_ERR_TIMEOUT(-12) timeout.
 */
int32_t mspeech_framework_get_wifi_credentials(MSpeechFrameworkHandle *handle, char *ssid,
                                               uint32_t ssid_size, char *password,
                                               uint32_t password_size);

/**
 * @brief Set LED RGB.
 * @param led_type Effect type (1 charging / 2 voice / 3 breathing gradient).
 * @param duration Interval period for each color.
 * @param data RGB data; must not be NULL when size > 0.
 * @param size Data size in bytes.
 * @return 0 submitted; error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_set_led_rgb(MSpeechFrameworkHandle *handle, uint8_t led_type,
                                      uint32_t duration, const uint8_t *data, uint32_t size);

/**
 * @brief Set vibration.
 * @param status Switch (0 off / 1 on).
 * @param vibration_type Vibration type (0 all / 1 connection / 2 voice).
 * @param level Intensity level.
 * @param duration Duration.
 * @return 0 submitted; error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_set_vibration(MSpeechFrameworkHandle *handle, uint8_t status,
                                        uint8_t vibration_type, uint8_t level, uint32_t duration);

/**
 * @brief Read custom key parameters (results are reported via info callback 0x2C).
 * @param index Key index.
 * @return 0 submitted; error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_get_custom_key(MSpeechFrameworkHandle *handle, uint8_t index);

/**
 * @brief Set custom key.
 * @param type_ 1 standard key / 2 custom key.
 * @param index Key index.
 * @param key_type 0 normal key / 1 consume key.
 * @param data Key protocol data; must not be NULL when size > 0.
 * @param size Data size in bytes.
 * @return 0 submitted; error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_set_custom_key(MSpeechFrameworkHandle *handle, uint8_t type_,
                                         uint8_t index, uint8_t key_type, const uint8_t *data,
                                         uint32_t size);

/**
 * @brief Read LED brightness (results are reported via info callback 0x2E).
 * @param index Light index.
 * @return 0 submitted; error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_get_led_intensity(MSpeechFrameworkHandle *handle, uint8_t index);

/**
 * @brief Set LED brightness.
 * @param index Light index.
 * @param value Brightness value.
 * @return 0 submitted; error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_set_led_intensity(MSpeechFrameworkHandle *handle, uint8_t index,
                                            uint8_t value);

/**
 * @brief Read RGB backlight parameters (results are reported via info callback 0x2F).
 * @param index Parameter index.
 * @return 0 submitted; error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_get_rgb_backlight_param(MSpeechFrameworkHandle *handle, uint8_t index);

/**
 * @brief Set the RGB backlight parameters.
 * @param index Parameter index.
 * @param value Parameter value.
 * @return 0 submitted; error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_set_rgb_backlight_param(MSpeechFrameworkHandle *handle, uint8_t index,
                                                  uint8_t value);

/**
 * @brief Write the device MAC address.
 * @param mac ASCII hexadecimal string (NUL-terminated), must not be NULL.
 * @return 0 submitted; MSPEECH_ERR_INVALID_PARAMETER(-13) if it contains non-hexadecimal characters;
 *         MSPEECH_ERR_STRING_ERROR(-17) invalid UTF-8.
 */
int32_t mspeech_framework_write_device_mac(MSpeechFrameworkHandle *handle, const char *mac);

/**
 * @brief Enable or disable FTP transfer.
 * @param enable 0 disable / 1 enable.
 * @return 0 submitted; error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_set_ftp_transfer(MSpeechFrameworkHandle *handle, uint8_t enable);

/**
 * @brief Enable or disable FTP transfer and write the command_id of this 0x9C command to out_command_id.
 * @param enable 0 disable / 1 enable.
 * @param out_command_id Output command id; 0 means legacy protocol / not correlatable, >= 1 on success.
 * @return 0 submitted; MSPEECH_ERR_INVALID_PARAMETER(-13) if out_command_id is NULL;
 *         other error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_set_ftp_transfer_with_id(MSpeechFrameworkHandle *handle, uint8_t enable,
                                                   uint32_t *out_command_id);

/**
 * @brief Heartbeat report.
 * @param status Connection status.
 * @return 0 submitted; error codes same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_heart_beat(MSpeechFrameworkHandle *handle, uint8_t status);

/* ============================ Commands without parameters ============================ */

/** @brief Read protocol version (result reported via info callback 0x26). */
int32_t mspeech_framework_get_protocol_version(MSpeechFrameworkHandle *handle);
/** @brief Read DPI (result reported via action callback 0x12). */
int32_t mspeech_framework_get_dpi(MSpeechFrameworkHandle *handle);
/** @brief Read touchpad sensitivity (result reported via action callback 0x52). */
int32_t mspeech_framework_get_touchpad_sensitivity(MSpeechFrameworkHandle *handle);
/** @brief Read agent mode (result reported via info callback 0x30). */
int32_t mspeech_framework_get_agent_mode(MSpeechFrameworkHandle *handle);
/** @brief Clear task status. */
int32_t mspeech_framework_set_task_status_clear(MSpeechFrameworkHandle *handle);
/** @brief Start recording (audio reported via audio callback). */
int32_t mspeech_framework_start_record(MSpeechFrameworkHandle *handle);
/** @brief Stop recording. */
int32_t mspeech_framework_stop_record(MSpeechFrameworkHandle *handle);
/** @brief Read battery level (the result is reported via action callback 0x11). */
int32_t mspeech_framework_get_battery(MSpeechFrameworkHandle *handle);
/** @brief Read device version (the result is reported via info callback 0x21). */
int32_t mspeech_framework_get_device_version(MSpeechFrameworkHandle *handle);
/** @brief Read Dongle version (the result is reported via info callback 0x23). */
int32_t mspeech_framework_get_dongle_version(MSpeechFrameworkHandle *handle);
/** @brief Read device MAC (the result is reported via info callback 0x22). */
int32_t mspeech_framework_get_device_macaddr(MSpeechFrameworkHandle *handle);
/** @brief Read Dongle MAC (the result is reported via info callback 0x24). */
int32_t mspeech_framework_get_dongle_macaddr(MSpeechFrameworkHandle *handle);
/** @brief Read device product serial number (the result is reported via info callback 0x25). */
int32_t mspeech_framework_get_device_product_no(MSpeechFrameworkHandle *handle);
/** @brief Trigger sincheck. */
int32_t mspeech_framework_start_sincheck(MSpeechFrameworkHandle *handle);
/** @brief Read theme (the result is reported via info callback 0x28). */
int32_t mspeech_framework_get_theme(MSpeechFrameworkHandle *handle);
/** @brief Read page-turning mode (the result is reported via info callback 0x29). */
int32_t mspeech_framework_get_flip_page(MSpeechFrameworkHandle *handle);
/** @brief Read subtitle on-screen status (the result is reported via info callback 0x2A). */
int32_t mspeech_framework_get_subtitle_status(MSpeechFrameworkHandle *handle);
/** @brief Read work mode (the result is reported via info callback 0x2B). */
int32_t mspeech_framework_get_work_mode(MSpeechFrameworkHandle *handle);
/** @brief Read the report rate (the result is reported via action callback 0x40). */
int32_t mspeech_framework_get_polling_rate(MSpeechFrameworkHandle *handle);
/** @brief Read the laser mode (the result is reported via event callback 0x08). */
int32_t mspeech_framework_get_laser_mode(MSpeechFrameworkHandle *handle);
/** @brief Read the scroll wheel mode (the result is reported via action callback 0x45). */
int32_t mspeech_framework_get_wheel_mode(MSpeechFrameworkHandle *handle);
/** @brief Read the playback volume. */
int32_t mspeech_framework_get_player_volume(MSpeechFrameworkHandle *handle);
/** @brief Read the heartbeat interval. */
int32_t mspeech_framework_get_time_heart_beat(MSpeechFrameworkHandle *handle);
/** @brief Read adaptive modulation (the result is reported via action callback 0x51). */
int32_t mspeech_framework_get_adaptive_modulation(MSpeechFrameworkHandle *handle);
/** @brief Read the number of unsynced files (the result is reported via action callback 0x9D). */
int32_t mspeech_framework_get_unsynced_file_count(MSpeechFrameworkHandle *handle);
/** @brief Report the host system type (the library sends the value obtained internally per platform). */
int32_t mspeech_framework_set_os_type(MSpeechFrameworkHandle *handle);

/* ============================ u32 single-value commands ============================ */

/** @brief Set the DPI. */
int32_t mspeech_framework_set_dpi(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Set the touchpad sensitivity. */
int32_t mspeech_framework_set_touchpad_sensitivity(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Set the report rate. */
int32_t mspeech_framework_set_polling_rate(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Set the sleep time. */
int32_t mspeech_framework_set_sleep_time(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Set the page-turning mode. */
int32_t mspeech_framework_set_flip_page(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Set the laser mode. */
int32_t mspeech_framework_set_laser_mode(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Set the scroll wheel mode. */
int32_t mspeech_framework_set_wheel_mode(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Set the playback volume. */
int32_t mspeech_framework_set_player_volume(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Play a prompt tone (value is the tone index). */
int32_t mspeech_framework_player_play(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Set the heartbeat interval. */
int32_t mspeech_framework_set_time_heart_beat(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Set adaptive modulation. */
int32_t mspeech_framework_set_adaptive_modulation(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Set the UTC timestamp. */
int32_t mspeech_framework_set_utc_timestamp(MSpeechFrameworkHandle *handle, uint32_t value);
/** @brief Set the handshake information flag bit. */
int32_t mspeech_framework_set_handshake_info(MSpeechFrameworkHandle *handle, uint32_t value);

/* ============================ Composite parameter commands ============================ */

/**
 * @brief Set the agent mode.
 * @param index Agent mode index.
 * @param model_name Model name (NUL-terminated); must not be NULL.
 * @return 0 submitted; MSPEECH_ERR_INVALID_PARAMETER(-13) if the model name is NULL;
 *         MSPEECH_ERR_STRING_ERROR(-17) for invalid UTF-8.
 */
int32_t mspeech_framework_set_agent_mode(MSpeechFrameworkHandle *handle, uint8_t index,
                                         const char *model_name);

/**
 * @brief Reports a task status snapshot.
 * @param overflow Overflow count.
 * @param tasks Task array, 5 bytes per entry [state, token(little-endian u32)]; must not be NULL when count > 0.
 * @param count Number of tasks, at most 12 entries are taken.
 * @return 0 if submitted; MSPEECH_ERR_INVALID_PARAMETER(-13) if tasks is NULL.
 */
int32_t mspeech_framework_set_task_status_snapshot(MSpeechFrameworkHandle *handle,
                                                   uint16_t overflow, const uint8_t *tasks,
                                                   uint32_t count);

/**
 * @brief Updates the status of a single task.
 * @param token Task token.
 * @param state Task state.
 * @return 0 if submitted; error codes are the same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_set_task_status_state_set(MSpeechFrameworkHandle *handle, uint32_t token,
                                                    uint8_t state);

/**
 * @brief Sets the recording channel size.
 * @param size Channel size.
 * @return 0 if submitted; error codes are the same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_set_record_channel_size(MSpeechFrameworkHandle *handle, uint32_t size);

/* ==================== command_id-associated recording commands (ABI 2) ==================== */

/**
 * @brief Starts recording and writes the command_id of this command to out_id.
 * @param out_id Output command id; 0 indicates the legacy protocol (cannot be associated), >= 1 on success.
 * @return 0 if submitted; MSPEECH_ERR_INVALID_PARAMETER(-13) if out_id is NULL.
 */
int32_t mspeech_framework_start_record_with_id(MSpeechFrameworkHandle *handle, uint32_t *out_id);

/**
 * @brief Stops recording and writes the command_id of this command to out_id; semantics are the same as above.
 * @param out_id Output command id; 0 indicates the legacy protocol (cannot be associated), >= 1 on success.
 * @return 0 if submitted; MSPEECH_ERR_INVALID_PARAMETER(-13) if out_id is NULL.
 */
int32_t mspeech_framework_stop_record_with_id(MSpeechFrameworkHandle *handle, uint32_t *out_id);

/**
 * @brief Reports the number of unsynced files.
 * @param value Number of unsynced files.
 * @return 0 if submitted; error codes are the same as mspeech_framework_append_data().
 */
int32_t mspeech_framework_set_unsynced_file_count(MSpeechFrameworkHandle *handle, uint32_t value);

/* ============================ Slave OTA ============================ */

int32_t mspeech_framework_get_slave_device_version(MSpeechFrameworkHandle *handle);
int32_t mspeech_framework_slave_ota_command(MSpeechFrameworkHandle *handle, uint8_t phase, const uint8_t *target6, const uint8_t *data, uint32_t size);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_FRAMEWORK_H */
