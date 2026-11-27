/**
 * @file mspeech_usb_manager.h
 * @brief libmspeech_usb_manager (mspeech-usb-manager) C ABI: USB receiver (Dongle)
 *        session management and protocol send/receive (single-link / multi-link / wired modes).
 *
 * Return values are uniformly int32 error codes: 0 success, negative failure (see mspeech_errors.h);
 * the failure reason can be read via mspeech_usb_manager_last_error().
 *
 * Threading model: identical to framework - after create, it internally holds a core thread (protocol state machine) and a dispatch thread;
 * all interfaces can be called from any thread, commands wait at most 2 seconds; callbacks are all triggered on the dispatch thread, the data pointer
 * is valid only during the callback; destroy() can be called from within a callback (internal deferred join, no self-deadlock).
 *
 * Typical flow:
 *   create(device_type, event_cb, write_cb, user, &handle)
 *   -> append_data(rx) continuously feeds link data
 *   -> drive business logic via event_cb's 0x41 scan results and 0x1/0x2 connect/disconnect events
 *   -> scan_device / connect_device / remove_device / convert_to_usb_data issue commands
 *   -> destroy(handle)
 */

#ifndef MSPEECH_USB_MANAGER_H
#define MSPEECH_USB_MANAGER_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Opaque manager handle (created by mspeech_usb_manager_create).
 */
typedef struct MSpeechUsbManagerHandle MSpeechUsbManagerHandle;

/**
 * @brief Event callback.
 * @param code Event code, from mspeech_usb_manager_event_type; also forwards
 *             the Dongle version (0x23)/MAC (0x24) from mspeech_framework_info_type.
 * @param data Payload pointer, valid only during this callback; NULL when there is no payload.
 * @param size Payload size in bytes.
 * @param user User context passed in at creation.
 */
typedef void (*MspeechUsbManagerEventCallback)(int32_t code, const uint8_t *data, int32_t size,
                                               void *user);

/**
 * @brief Write-data callback (hands the data to be sent to the actual link).
 * @param data Data to write, valid only during this callback.
 * @param size Data size in bytes.
 * @param user User context passed in at creation.
 * @return Ignored (the current implementation does not use the return value).
 */
typedef int32_t (*MspeechUsbManagerWriteCallback)(const uint8_t *data, int32_t size, void *user);

/**
 * @brief Receiver working mode (create's device_type).
 */
typedef enum mspeech_usb_device_type {
    /** Single-link dongle (1 wireless sub-device) */
    MSPEECH_USB_SINGLE_DONGLE = 1,
    /** Multi-link dongle (can scan and connect multiple sub-devices) */
    MSPEECH_USB_MULTI_DONGLE = 2,
    /** Wired dongle */
    MSPEECH_USB_CABLE_DONGLE = 3
} mspeech_usb_device_type;

/**
 * @brief Event callback codes (event_cb's code).
 */
typedef enum mspeech_usb_manager_event_type {
    /** Passthrough data (sub-device reply packets forwarded in multi-link mode) */
    MSPEECH_USB_MANAGER_EVENT_TRANSPOND = 0x40,
    /** Sub-device scanned (payload is the scan data structure, see the Python-side parsing) */
    MSPEECH_USB_MANAGER_EVENT_SCAN = 0x41,
    /** Sub-device connected (payload is the connection data) */
    MSPEECH_USB_MANAGER_EVENT_CONNECTED = 0x42,
    /** Sub-device disconnected (payload is disconnect data) */
    MSPEECH_USB_MANAGER_EVENT_DISCONNECT = 0x43,
    /** OTA start feedback: 1 byte [1] success / [0] failure */
    MSPEECH_USB_MANAGER_EVENT_START_OTA = 0x44,
    /** OTA data update feedback: 4-byte little-endian progress index; on failure it is 1 byte [0] */
    MSPEECH_USB_MANAGER_EVENT_UPDATE_OTA = 0x45,
    /** OTA end feedback: 1-byte result (1 success / 0 failure) */
    MSPEECH_USB_MANAGER_EVENT_END_OTA = 0x46,
    /** Receiver product serial number: 4 bytes */
    MSPEECH_USB_MANAGER_EVENT_PRODUCT_NO = 0x47,
    /** Raw protocol frame reported in single-link mode (complete frame bytes) */
    MSPEECH_USB_MANAGER_EVENT_APPEND = 0x48
} mspeech_usb_manager_event_type;

/**
 * @brief Returns the ABI version number.
 * @return Always returns 1.
 */
int32_t mspeech_usb_manager_abi_version(void);

/**
 * @brief Creates the manager and starts the core/dispatch threads.
 *
 * @param device_type Working mode, taken from mspeech_usb_device_type.
 * @param event_cb Event callback, may be NULL.
 * @param write_cb Write-data callback, may be NULL (when NULL, no data is sent to the link).
 * @param user User context passed through to the callbacks; must remain valid until the handle is destroyed.
 * @param out Output handle; set to NULL on failure.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) if out is NULL or device_type is invalid.
 */
int32_t mspeech_usb_manager_create(int32_t device_type, MspeechUsbManagerEventCallback event_cb,
                                   MspeechUsbManagerWriteCallback write_cb, void *user,
                                   MSpeechUsbManagerHandle **out);

/**
 * @brief Releases the handle (stops threads and frees memory).
 *
 * Call once: the same pointer must not be destroyed twice; may be called from within a dispatch-thread callback (join is deferred internally).
 *
 * @return 0 on success; MSPEECH_ERR_INVALID_HANDLE(-20) if the handle is NULL.
 */
int32_t mspeech_usb_manager_destroy(MSpeechUsbManagerHandle *handle);

/**
 * @brief Appends a chunk of received data from the link (framing/parsing is handled internally).
 * @param data Received data; must not be NULL when size > 0.
 * @param size Data length (bytes).
 * @return 0 if enqueued; MSPEECH_ERR_INVALID_HANDLE(-20);
 *         MSPEECH_ERR_INVALID_PARAMETER(-13) if data is empty;
 *         MSPEECH_ERR_NOT_INITIALIZED(-16) if not created;
 *         MSPEECH_ERR_DISCONNECTED(-3) if the core thread has exited.
 */
int32_t mspeech_usb_manager_append_data(MSpeechUsbManagerHandle *handle, const uint8_t *data,
                                        uint32_t size);

/**
 * @brief Converts data to be forwarded to a sub-device into a format the receiver can forward and writes it back to the link.
 * @param mac6 Destination sub-device MAC, 6 bytes, must not be NULL.
 * @param data Raw data; must not be NULL when size > 0.
 * @param size Data length (bytes).
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) if a parameter is NULL; for other negative error codes see the header file conventions.
 */
int32_t mspeech_usb_manager_convert_to_usb_data(MSpeechUsbManagerHandle *handle,
                                                const uint8_t *mac6, const uint8_t *data,
                                                uint32_t size);

/**
 * @brief Issues a sub-device scan command (results are reported via the 0x41 event).
 * @param timer_ms Scan duration (milliseconds).
 * @param rssi Scan distance threshold (dB).
 * @return 0 if submitted; negative error codes are the same as append_data.
 */
int32_t mspeech_usb_manager_scan_device(MSpeechUsbManagerHandle *handle, uint32_t timer_ms,
                                        uint8_t rssi);

/**
 * @brief Query the currently connected sub-devices (results reported via event callback).
 * @return 0 submitted; negative error codes as above.
 */
int32_t mspeech_usb_manager_get_connected_device(MSpeechUsbManagerHandle *handle);

/**
 * @brief Connect the specified sub-device.
 * @param mac6 Sub-device MAC, 6 bytes, must not be NULL.
 * @return 0 submitted; negative error codes as above.
 */
int32_t mspeech_usb_manager_connect_device(MSpeechUsbManagerHandle *handle, const uint8_t *mac6);

/**
 * @brief Remove (disconnect) the specified sub-device.
 * @param mac6 Sub-device MAC, 6 bytes, must not be NULL.
 * @return 0 submitted; negative error codes as above.
 */
int32_t mspeech_usb_manager_remove_device(MSpeechUsbManagerHandle *handle, const uint8_t *mac6);

/**
 * @brief Delete all sub-device pairing information stored in the receiver.
 * @return 0 submitted; negative error codes as above.
 */
int32_t mspeech_usb_manager_reset_device(MSpeechUsbManagerHandle *handle);

/**
 * @brief Read the receiver product series number (result reported via 0x47 event).
 * @return 0 submitted; negative error codes as above.
 */
int32_t mspeech_usb_manager_get_master_product_no(MSpeechUsbManagerHandle *handle);

/**
 * @brief Read the receiver version (result reported via info callback 0x23).
 * @return 0 submitted; negative error codes as above.
 */
int32_t mspeech_usb_manager_get_master_version(MSpeechUsbManagerHandle *handle);

/**
 * @brief Read the receiver MAC (result reported via info callback 0x24).
 * @return 0 submitted; negative error codes as above.
 */
int32_t mspeech_usb_manager_get_master_mac(MSpeechUsbManagerHandle *handle);

/**
 * @brief Start receiver OTA.
 * @param session 16-byte OTA session key, must not be NULL.
 * @param session_size Must be 16.
 * @param firmware Firmware data, may be NULL (when firmware_size is 0).
 * @param firmware_size Firmware size in bytes.
 * @return 1 OTA negotiation entered; 0 an OTA is already in progress or the manager determined the parameters invalid;
 *         MSPEECH_ERR_INVALID_PARAMETER(-13) argument length mismatch.
 */
int32_t mspeech_usb_manager_start_ota(MSpeechUsbManagerHandle *handle, const uint8_t *session,
                                      uint32_t session_size, const uint8_t *firmware,
                                      uint32_t firmware_size);

/**
 * @brief End OTA.
 * @param value 1 indicates successful termination, any other value indicates failed termination.
 * @return 0 submitted; negative error codes same as append_data.
 */
int32_t mspeech_usb_manager_end_ota(MSpeechUsbManagerHandle *handle, uint8_t value);

/**
 * @brief Read the most recent error text (UTF-8, NUL-terminated).
 * @param out Output buffer; must not be NULL when size > 0.
 * @param size Buffer size in bytes.
 * @return Number of bytes written (excluding the terminating NUL).
 */
int32_t mspeech_usb_manager_last_error(char *out, uint32_t size);

/**
 * @brief Query OTA attribute negotiation status bits (returns 0 for a null handle).
 *
 * Bit meanings: bit0 OTA in progress; bit1 receiver version obtained; bit2 receiver MAC obtained;
 * bit3 receiver product series number obtained.
 *
 * @return Status bits; returns 0 on failure.
 */
uint16_t mspeech_usb_manager_ota_step(MSpeechUsbManagerHandle *handle);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_USB_MANAGER_H */
