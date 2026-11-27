/**
 * @file mspeech_usb.h
 * @brief libmspeech_usb (mspeech-usb) C ABI.
 *
 * This library provides low-level USB send/receive primitives: enumerate devices matching a VID/PID, and open interrupt endpoints to send and receive data.
 * Return values follow the boolean semantics of the legacy interface (1 success / 0 failure), unlike the unified error codes (negative numbers).
 *
 * Usage order (consistent with the legacy C SDK):
 *   1. Call mspeech_usb_scan() to find the target device (the upper layer may also construct MSpeechUsbInfo itself);
 *   2. Prepare a struct MSpeechUsb instance and call mspeech_usb_construct() to fill in the function pointers;
 *   3. usb->init(&usb, &info, recv_cb, remove_cb) opens the device;
 *   4. Call usb->read() in a loop in a separate thread; other threads call usb->write() to write data;
 *   5. On exit, usb->stop() stops the read loop and usb->uninit() releases the device.
 *
 * Threading constraints: write() may be called concurrently with read(); stop() only sets an internal running flag, and the read loop returns
 * within 1 second (USB interrupt read timeout); uninit() waits for the read thread to exit before releasing the interface,
 * so do not call uninit() synchronously inside the read() receive callback.
 */

#ifndef MSPEECH_USB_H
#define MSPEECH_USB_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief USB device information.
 */
typedef struct MSpeechUsbInfo {
    /** Vendor ID */
    uint16_t vendor_id;
    /** Product ID */
    uint16_t product_id;
    /** Device identifier: `(bus_number << 8) | usb_address` (unique across buses) */
    uint32_t device_address;
    /** Device type (high byte of bcdDevice in the device descriptor) */
    uint8_t device_type;
} MSpeechUsbInfo;

/**
 * @brief Receive data callback.
 * @param param User context passed at construction time (currently always NULL).
 * @param data  Pointer to the received data; valid only during this callback, copy it yourself if you need to retain it.
 * @param size  Data length (bytes).
 */
typedef void (*MSpeechUsbReceiverCb)(void *param, uint8_t *data, uint32_t size);

/**
 * @brief Device removal callback (triggered when the read loop detects NoDevice/Io errors).
 * @param param User context (currently always NULL).
 */
typedef void (*MSpeechUsbRemoveCb)(void *param);

/**
 * @brief USB device operation handle.
 *
 * Callers only need to allocate memory for the struct; the function pointers are filled in by mspeech_usb_construct();
 * the fields themselves should not be assigned manually (function pointers are NULL when not constructed).
 */
typedef struct MSpeechUsb {
    /** Receive data callback (set by init) */
    MSpeechUsbReceiverCb receive_callback;
    /** Internal device handle (opaque; callers must not access it) */
    void *handle;
    /**
     * @brief Open the device.
     * @param usb Pointer to this struct
     * @param info Target device information (VID/PID/address must match the enumeration result)
     * @param receive_cb Data receive callback (must not be NULL)
     * @param remove_cb Device removal callback (must not be NULL)
     * @return 1 on success; 0 on failure (null parameter, device not found, duplicate init)
     */
    int (*init)(struct MSpeechUsb *usb, MSpeechUsbInfo *info, MSpeechUsbReceiverCb receive_cb,
                MSpeechUsbRemoveCb remove_cb);
    /**
     * @brief Blocking read loop; invokes receive_callback when data arrives.
     * @return 1 if stopped normally by stop(); 0 if the handle is invalid or the device was removed (remove_cb is triggered in that case)
     */
    int (*read)(struct MSpeechUsb *usb);
    /**
     * @brief Requests the read loop to stop (may be called from another thread).
     * @return 1
     */
    int (*stop)(struct MSpeechUsb *usb);
    /**
     * @brief Writes data to the interrupt OUT endpoint (1-second timeout).
     * @return 1 on success; 0 on failure (null argument, not open, write timeout)
     */
    int (*write)(struct MSpeechUsb *usb, uint8_t *data, uint32_t size);
    /**
     * @brief Stops the read loop and releases the device interface (waits for the read thread to exit, up to about 3 seconds).
     * @return 1
     */
    int (*uninit)(struct MSpeechUsb *usb);
} MSpeechUsb;

/**
 * @brief Enumerates local USB devices matching the VID/PID.
 *
 * Executes synchronously; callback is invoked exactly once only if at least one device is found, and the infos array is valid only for the duration of the callback.
 * No callback is invoked if no device is found or enumeration fails.
 *
 * @param callback  Result callback, must not be NULL.
 * @param vendor_id Vendor ID filter.
 * @param product_id Product ID filter.
 */
void mspeech_usb_scan(void (*callback)(MSpeechUsbInfo *infos, int count), uint16_t vendor_id,
                      uint16_t product_id);

/**
 * @brief Fills in all function pointers of MSpeechUsb.
 *
 * Idempotent: if the handle is already open (handle is non-NULL), nothing is modified, avoiding device leaks.
 * Repeated calls on the same struct are safe.
 *
 * @param usb MSpeechUsb instance allocated by the caller.
 */
void mspeech_usb_construct(MSpeechUsb *usb);

/**
 * @brief Registers a USB hotplug callback (placeholder interface; has no effect in the current implementation).
 * @param callback Removal callback.
 * @return Always returns 1.
 */
int32_t mspeech_usb_hotplug_init(MSpeechUsbRemoveCb callback);

/**
 * @brief Unregisters the USB hotplug callback (placeholder interface; has no effect in the current implementation).
 * @return Always returns 1.
 */
int32_t mspeech_usb_hotplug_uninit(void);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_USB_H */
