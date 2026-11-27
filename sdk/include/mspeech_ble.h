/**
 * @file mspeech_ble.h
 * @brief libmspeech_ble (mspeech-ble) C ABI: BLE scan / connect / send-receive.
 *
 * Return values are uniformly int32 error codes: 0 success, negative failure (see mspeech_errors.h);
 * The failure reason can be read via mspeech_ble_last_error().
 *
 * Threading model: all interfaces can be called from any thread; events (device scanned, link setup started, connected, data received,
 * disconnected) are triggered on the library's internal dispatch thread via the registered callback. Any mspeech_ble_* interface can be safely called inside the callback
 * (including mspeech_ble_uninit(), which defers destruction internally and will not self-deadlock).
 *
 * Typical flow:
 *   mspeech_ble_init(cb) -> mspeech_ble_start_scan(names, paired_only)
 *   -> callback code=1004 obtains the address -> mspeech_ble_connect(addr)
 *   -> callback code=1010 link setup started / code=3 connected / code=1005 data received / code=4 disconnected
 *   -> mspeech_ble_write(addr, data, size) -> mspeech_ble_uninit()
 *
 * Disconnect semantics fall into two kinds:
 *   - User-initiated disconnect: mspeech_ble_disconnect(addr), the platform clears the auto-reconnect intent;
 *   - Host internally reclaims the session: mspeech_ble_release(addr), which releases only the link and preserves the reconnect intent.
 *
 * Compatibility (1010 is a purely additive event code):
 *   - Old hosts ignore unknown codes outright (`ble_event_cb` in device_manager is `_ => return`),
 *     so old hosts can load the new library and will not behave abnormally because of 1010;
 *   - Old versions of libmspeech_ble do not emit 1010: new hosts must not rely on it; in that case the host keeps no "link setup budget",
 *     and only a short "waiting for 1010" bridge (one reconnect window + 1s) defers reclamation after each connect,
 *     after which the reconnect window still falls back to the old 5s behavior (when link setup is slower than 5s, the newly established link may still be torn down).
 *     This limitation holds only when an old BLE library is mixed in, and disappears as the library is upgraded.
 *   - No ABI version is incremented this time: the BLE domain library has no ABI version symbol, and 1010 only adds one enum value;
 *     function signatures, struct layouts and the export table are unchanged; `mspeech_dm_abi_version()` remains 2.
 *
 * Host-side "link setup budget" definition (the domain library only emits events; the budget is accounted for by the host):
 *   - 1010 is the anchor for a **single attempt**: the 30s budget covers only "this one real link setup", **not** the
 *     total cap of an offline session. If the platform keeps initiating new attempts after a resultless failure, each 1010 re-anchors and refreshes the budget;
 *     only after new attempts stop does the last attempt's budget expire and settle.
 *   - Clearing the account happens only on: receiving CONNECTED(3), dropping while the session is actually in Ready/Handshaking,
 *     user-initiated disconnect, or session removal/stop. A DISCONNECTED(4) arriving when the session is already Offline may be
 *     a settlement the platform sends before initiating a new connection, or a stale callback (macOS `didDisconnectPeripheral` may
 *     arrive later than 1010); the host **must not** clear the account based on it — otherwise it wipes out the just-anchored new budget, and the 5s window
 *     then immediately queues a Release that tears down the new link being established.
 *   - Known cleanup boundary: if a session was never established for an address (link setup failed and there is no session), its anchor record
 *     will not expire and be evicted on its own; it can only be cleaned up by a subsequent successful link setup, device removal, or stop; different failed addresses
 *     each leave one entry behind.
 *   - The "waiting for 1010" bridge only works when the platform thread can be scheduled in time: if the platform thread is blocked by synchronous
 *     link setup for other devices for longer than one bridge window (6s), the bridge expires first and the host reverts to the old 5s behavior.
 *   - The bridge is an **absolute deadline**: an existing entry for the same address (including one already past its deadline that simply has not yet been cleaned up by the next tick
 *     is not restarted, so even if `Found` arrives before the tick it cannot extend the deadline; expired entries are
 *     cleared by the next tick, and within the same tick round an expired window is reclaimed as usual and a `Release` is issued once.
 *
 * Logging (since YAO-38, the log bundle carries Bluetooth logs automatically and no longer relies on %TEMP%):
 *   - DLL internal logs are merged into the SDK unified log sink by default: written to the `MS_LOG_FILE` injected by the host
 *     (`~/.Assistant5/logs/sdk.log` for Assistant5), in a format exactly identical to sdk.log
 *     (UTC `[YYYY-MM-DD HH:MM:SS.mmm LEVEL target]`), with target fixed to `mspeech_ble`;
 *     the level is controlled by `MS_LOG_LEVEL` (default Info; set `debug` to enable debug logging).
 *   - `WIN_BLE_LOG_FILE` is kept as an "explicit override": once set, it writes **only** to that file (the format/level convention
 *     is the same, retaining the old 5MB startup cap), and no longer writes sdk.log; if unset or empty, the default path is used.
 *     The override sink is owned by the BLE library itself (not relying on the unified sink's global singleton), so **under domain library load order
 *     it still takes effect** — even if the host (e.g. the `mspeech_device` domain library) has already initialized the unified sink according to
 *     `MS_LOG_FILE` when loading (`init_at` only takes effect the first time and does not switch the destination,
 *     and its return value does not mean "the path has been switched"). If opening the override file fails, it degrades to the unified sink,
 *     and leaves a WARN marker `win_ble_log_file override unavailable`.
 *   - `%TEMP%\win_ble_lib.log` is no longer written by default, and timestamps are no longer epoch seconds, so no conversion is needed when reading.
 *     Log rotation/cleanup is handled uniformly by the host (Assistant5 `clean_old_logs`); this library does not separately manage
 *     size or double-write.
 *   - When neither environment variable is configured, DLL internal logging is a no-op (consistent with other domain libraries).
 */

#ifndef MSPEECH_BLE_H
#define MSPEECH_BLE_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief BLE event callback.
 * @param code Event code, one of mspeech_ble_event_type.
 * @param data Event payload, valid only during this callback; NULL when there is no payload.
 * @param length Number of bytes in data; 0 when there is no payload.
 * @param device_addr Device address (NUL-terminated), valid only during this callback.
 */
typedef void (*MSpeechBleCallback)(uint16_t code, const uint8_t *data, int32_t length,
                                   const char *device_addr);

/**
 * @brief BLE event codes.
 */
typedef enum mspeech_ble_event_type {
    /** Device connected (device_addr is the device address, no payload) */
    MSPEECH_BLE_EVENT_CONNECTED = 3,
    /** Device disconnected (device_addr is the device address, no payload) */
    MSPEECH_BLE_EVENT_DISCONNECTED = 4,
    /** Device scanned (device_addr is the device address, no payload) */
    MSPEECH_BLE_EVENT_FOUND = 1004,
    /** Device data received (data/length is the data content) */
    MSPEECH_BLE_EVENT_DATA = 1005,
    /**
     * The platform **actually** initiated a new link setup (device_addr is the device address, no payload).
     *
     * Send timing is fixed: after the no-op determination, after generation advancement, and before synchronous link setup.
     * No-op connections (already connected and the link still exists / already Connecting) are **not reported**.
     * The host uses it to anchor the link setup budget in scenarios where "link setup may be far slower than the reconnect window": each 1010 starts a
     * **single attempt** budget (30s, not the total cap of an offline session; continuous new attempts refresh the anchor).
     * CONNECTED(3) means this attempt ended successfully; DISCONNECTED(4) means this attempt ended only when the session is still in
     * Ready/Handshaking (this link really dropped); a disconnect arriving when the session is already Offline
     * is a settlement/stale callback and does not clear the new budget (see the compatibility notes at the top of the file).
     *
     * 1010 and `MSPEECH_DM_EVENT_BLE_WRITE` (1006) are different values: 1006 is still the
     * "BLE write complete" event code emitted by dm; this enum occupies 1010 to avoid the same value meaning different things. Old hosts ignore unknown
     * codes.
     */
    MSPEECH_BLE_EVENT_CONNECT_STARTED = 1010
} mspeech_ble_event_type;

/**
 * @brief Initialize the BLE module and register the event callback.
 *
 * Repeated calls do not recreate the instance, only replace the callback and return 0; the BLE instance is globally unique within the process.
 *
 * @param callback Event callback, must not be NULL.
 * @return 0 success; MSPEECH_ERR_INVALID_PARAMETER(-13) if callback is NULL;
 *         MSPEECH_ERR_PLATFORM(-11) if platform thread/adapter initialization fails.
 */
int32_t mspeech_ble_init(MSpeechBleCallback callback);

/**
 * @brief Deinitialize: stop scanning, disconnect all connections, reclaim threads.
 *
 * Idempotent; repeated calls return 0; can be called inside an event callback (destruction is deferred internally and will not deadlock).
 *
 * @return 0.
 */
int32_t mspeech_ble_uninit(void);

/**
 * @brief Start scanning for BLE devices.
 *
 * Scanned devices are reported via the MSPEECH_BLE_EVENT_FOUND(1004) callback.
 *
 * @param device_names Whitelist of device name prefixes, multiple separated by '|'; NULL or an empty string on Windows
 *                     reports no devices (the host must provide a whitelist); macOS keeps no filtering.
 * @param paired_only Non-zero to scan only system-paired devices (currently effective only on the Windows platform).
 * @return 0 success; MSPEECH_ERR_ALREADY_SCANNING(-14) if already scanning;
 *         MSPEECH_ERR_NOT_INITIALIZED(-16) if not initialized.
 */
int32_t mspeech_ble_start_scan(const char *device_names, int32_t paired_only);

/**
 * @brief Stop scanning (idempotency is state-determined: returns an error when not scanning).
 * @return 0 success; MSPEECH_ERR_NOT_SCANNING(-15) if not currently scanning;
 *         MSPEECH_ERR_NOT_INITIALIZED(-16) if not initialized.
 */
int32_t mspeech_ble_stop_scan(void);

/**
 * @brief Connect to the specified device.
 *
 * Only addresses that have appeared in scan results are accepted; the connection result is reported
 * asynchronously via MSPEECH_BLE_EVENT_CONNECTED(3).
 *
 * Returning 0 only means the command was enqueued; it does **not** mean a new link will actually be initiated this time: if already connected and the link is still up,
 * or it is already Connecting, the platform treats it as a no-op (short path) and no event is reported.
 * MSPEECH_BLE_EVENT_CONNECT_STARTED(1010).
 *
 * @param device_addr NUL-terminated device address string; must not be NULL.
 * @return 0 command enqueued; MSPEECH_ERR_INVALID_PARAMETER(-13) parameter is NULL;
 *         MSPEECH_ERR_STRING_ERROR(-17) address is not valid UTF-8;
 *         MSPEECH_ERR_DEVICE_NOT_FOUND(-1) address not in scan results;
 *         MSPEECH_ERR_NOT_INITIALIZED(-16) not initialized.
 */
int32_t mspeech_ble_connect(const char *device_addr);

/**
 * @brief Disconnect the specified device (user-initiated disconnect).
 *
 * Difference from mspeech_ble_release(): this API expresses a user-initiated disconnect; the platform side will clear
 * the automatic reconnect intent (macOS sets `user_connect=false`, after which it no longer reconnects automatically); to reclaim
 * sessions internally use mspeech_ble_release().
 *
 * @param device_addr NUL-terminated device address string; must not be NULL.
 * @return 0 command enqueued; -13/-17/-1/-16 have the same meaning as in mspeech_ble_connect().
 */
int32_t mspeech_ble_disconnect(const char *device_addr);

/**
 * @brief Internally release the link (does not express user intent).
 *
 * Used by the host to reclaim sessions internally (handshake failure, reconnect window expiry, device removal): tear down the link, clear the platform
 * connection table, release the WinRT/GATT (Windows) or CoreBluetooth (macOS) handle, but does **not** overwrite
 * the platform-side automatic reconnect intent; the device can still be reconnected once it becomes available again.
 *
 * Does not trigger MSPEECH_BLE_EVENT_DISCONNECTED (the caller already knows about this reclamation).
 *
 * Legacy library compatibility: this export is a pure addition; older libmspeech_ble versions lack it. If the host detects it is missing,
 * it should **keep the old behavior** (log a warning, do not release the link), and **must not** fall back to mspeech_ble_disconnect()
 * — the latter clears the automatic reconnect intent (macOS `user_connect=false`); once internal reclamation goes through it,
 * the device will never reconnect automatically again.
 *
 * @param device_addr NUL-terminated device address string; must not be NULL.
 * @return 0 command enqueued; -13/-17/-1/-16 have the same meaning as in mspeech_ble_connect().
 */
int32_t mspeech_ble_release(const char *device_addr);

/**
 * @brief Write data to the specified device.
 *
 * Returning 0 only means the command was enqueued; the actual write result is reflected asynchronously via callbacks and last_error.
 *
 * @param device_addr NUL-terminated device address string; must not be NULL.
 * @param data Data to write; must not be NULL when size > 0.
 * @param size Data length (bytes); may be 0.
 * @return 0 command enqueued; MSPEECH_ERR_DEVICE_NOT_FOUND(-1) unknown address;
 *         MSPEECH_ERR_DISCONNECTED(-3) device not yet connected;
 *         MSPEECH_ERR_INVALID_PARAMETER(-13) parameter is null;
 *         MSPEECH_ERR_STRING_ERROR(-17) address is not valid UTF-8;
 *         MSPEECH_ERR_NOT_INITIALIZED(-16) not initialized.
 */
int32_t mspeech_ble_write(const char *device_addr, const uint8_t *data, uint32_t size);

/**
 * @brief Query whether the device is currently connected.
 * @param device_addr NUL-terminated device address string; must not be NULL.
 * @return 1 connected; 0 not connected, unknown address, invalid parameter, or not initialized.
 */
int32_t mspeech_ble_is_connected(const char *device_addr);

/**
 * @brief Read the most recent error text (UTF-8, NUL-terminated, truncated at character boundaries).
 * @param out_buffer Output buffer; may be NULL.
 * @param buffer_size Buffer size in bytes.
 * @return Number of bytes written (excluding the terminating NUL); returns 0 when the buffer is NULL or the size is 0.
 */
int32_t mspeech_ble_last_error(char *out_buffer, uint32_t buffer_size);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_BLE_H */
