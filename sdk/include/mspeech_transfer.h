/**
 * @file mspeech_transfer.h
 * @brief libmspeech_transfer (mspeech-transfer) C ABI 2: fast transfer of device recording files
 *        (WiFi FTP hotspot / wired MD-REC direct copy; macOS / Windows, other platforms are stubs returning -26).
 *
 * Platform implementation: macOS WiFi uses CoreWLAN/networksetup; Windows WiFi uses netsh/ipconfig
 * (WLANProfile XML + netsh wlan connect, SSID verification 2s×15×3 attempts; output decoded
 * in three stages UTF-8→GBK→lossy). The FTP layer (suppaftp/socket2 source address binding) is identical on both platforms.
 *
 * Capability API (ABI 2, 16 symbols in total; the 8 ABI 1 symbols keep their signatures and semantics unchanged):
 *   - Skeleton: mspeech_transfer_abi_version / mspeech_transfer_last_error;
 *   - Handle: mspeech_transfer_create / start / cancel / status / destroy;
 *   - Device events: mspeech_transfer_notify_device_action (0x9C) /
 *     mspeech_transfer_notify_device_action_correlated (0x9C + command_id) /
 *     mspeech_transfer_notify_device_disconnected / capability;
 *   - 0x9D: mspeech_transfer_query_unsynced_count / notify_unsynced_count;
 *   - metadata: mspeech_transfer_mark_deleted_local / synced_names / is_synced.
 *
 * Pipeline (faithful to Assistant5):
 *   - WiFi: enable the device FTP hotspot (wait for the 0x9C receipt ≤ftp_ack_timeout_ms; value==1 means success,
 *     any value other than 1 immediately yields FTP_ENABLE_FAILED; on timeout fall back to reading credentials) → associate with the device hotspot
 *     (the system may show an authorization prompt) → wait for the device subnet address (FTP source binding) → FTP connect
 *     (5 attempts × 2s, ftp_connect_timeout_ms) → list (ftp_list_mode, depth 5, system
 *     metadata directories skipped, subdirectory failures tolerated) → pending-delete queue (matched across addresses by file name) → incremental comparison
 *     (metadata + output exists) → per-file `.part` resume (REST offset; cancel checked every 8 KiB
 *     with throttled byte-progress reporting; one retry on failure; size verification) → decode to 16kHz 16bit WAV
 *     (only `.opus` → `.wav`; channels probed from the file name: NOTE_ prefix means stereo) → metadata +
 *     resume `done` → inter-file file_throttle_ms (wifi default 1s) → finalization;
 *   - Wired: scan recordings in `source_path/RECORDS` (when `wired_source_mode="root"`, scan source_path
 *     itself) → pending-delete queue → incremental comparison (metadata + output exists) → copy to `.part`
 *     → decode/rename → delete the local copy (the source directory is untouched) → write metadata; no device/WiFi interaction,
 *     no inter-file throttling by default.
 *   - Teardown guarantee (finally runs on success/failure/cancel; a panic unwinding inside the worker is also caught by Drop):
 *     disable device FTP (set_ftp_transfer 0, sent whenever enabling was attempted, best-effort) + disconnect from the device
 *     hotspot (only when association succeeded, or the failure prefix is WIFI_NO_IP—association may have taken effect—and before disconnecting it verifies that the current SSID
 *     is still the device hotspot; when `remove_profile_on_disconnect=true`, the device hotspot
 *     network profile is deleted; user profiles are kept by default).
 *
 * config_json (start parameter; strings are trimmed first; whitespace-only is equivalent to the default):
 * @verbatim
 * {"mode":"wifi|wired",        // default wifi
 *  "addr":"…",                 // required for wifi; optional for wired: metadata device key (default "wired")
 *  "device_addr":"…",          // host alias for addr (addr takes precedence)
 *  "download_dir":"…",         // default $HOME/<channel dir>/OfflineRecordFiles (Windows %APPDATA%)
 *  "source_path":"…",          // required for wired: MD-REC mount directory (validated to exist and be a directory at parse time)
 *  "remote_dir":"…",           // default /RECORDS
 *  "filter_extension":"…",     // default .opus (an empty string matches all files)
 *  "hardware_ip":"…",          // default 192.168.0.1
 *  "ftp_port":21,              // default 21
 *  "ftp_user":"…",             // default FTPX
 *  "ftp_password":"…",         // default 12345678
 *  "resume":true,              // resumable transfer (wifi default true; wired default false)
 *  "resume_path":"…",          // default $HOME/<channel dir>/runtime_cache/wifi_transfer_tasks.json
 *  "metadata_path":"…",        // default <download_dir>/metadata.json
 *  "timestamp_local":true,     // metadata timestamps use local time (default true; false=UTC)
 *  "wired_source_mode":"records|root", // default records
 *  "ftp_list_mode":"cwd|path", // default cwd (CWD-before-LIST, device compatibility)
 *  "ftp_session_mode":"per_task|per_operation", // default per_operation
 *  "ftp_connect_timeout_ms":30000,
 *  "ftp_ack_timeout_ms":15000,
 *  "ip_poll_timeout_ms":5000,
 *  "file_throttle_ms":1000,    // default wifi 1000, wired 0
 *  "prepare_only":false,      // true pauses after scan/cleanup/diff
 *  "prepare_timeout_ms":120000,
 *  "wifi_settle_ms":1000,
 *  "remove_profile_on_disconnect":false}
 * @endverbatim
 * NULL / empty string / invalid JSON / missing required fields → -13 (INVALID_SOURCE is used for an invalid wired directory).
 *
 * Return values are uniformly int32 error codes: 0 success, negative values indicate failure (see mspeech_errors.h);
 * the failure reason can be read via mspeech_transfer_last_error(). The set actually used by this library:
 *   -13 invalid parameter (NULL handle/callback/output buffer, invalid config JSON, missing addr for wifi,
 *       wifi start without a dm handle passed at create / 0x9D query);
 *   -21 invalid state (cancel while Idle);
 *   -25 insufficient output buffer (status/capability/metadata JSON; including the trailing NUL; no bytes are written);
 *   -26 unsupported platform (all capability APIs short-circuit on platforms other than macOS/Windows);
 *   -28 busy (repeated start while a task is already running);
 *   -30 system/network/FTP failure (FTP_CONNECT_FAILED / FTP_LIST_FAILED /
 *       TRANSFER_ERROR / FTP_ENABLE_TIMEOUT; start on a detached handle is also -30,
 *       message contains "handle unusable");
 *   -33 permission/hotspot connection failures (WIFI_CONNECT_FAILED / WIFI_NO_IP /
 *       FTP_ENABLE_FAILED);
 *   -99 FFI boundary panic fallback.
 *
 * Event JSON (callback registered by create; the event_json pointer is valid only during this callback):
 * @verbatim
 * {"action":"transfer","event":"state","status":"ftp_enabling|connecting_wifi|connected_wifi|connecting_ftp|syncing|prepared|transferring|decoding|completed|error|cancelled|done","phase":"…","stage":"wifi_connect|ftp_connect|compare|transfer|decode|ready|completed|error|cancelled|preparing","device_addr":"…","progress":0-100,"percent":0.0-100.0,"message":"…","current_file":"…","total":N,"total_files":N,"synced":N,"synced_files":N,"error_code":"…","error_detail":"…","failed_files":["…"],"bytes_done":N,"bytes_total":N}
 * {"action":"transfer","event":"prepared","files":[{"name":"x.opus","wav_name":"x.wav","size":N,"full_path":"/RECORDS/x.opus","modified":"MM-DD HH:MM","synced":false}]}
 * {"action":"transfer","event":"file","name":"x.opus","index":1,"total":N,"ok":true,"error":"","error_code":"","size":N,"bytes_done":N,"output_path":"…","wav_name":"x.wav"}
 * {"action":"transfer","event":"completed","synced":N,"total":N,"failed":["…"],"failed_files":[{"name":"x.opus","error_code":"FTP_RETR_FAILED","error":"…"}],"failed_count":N,"unsynced_count":N,"outcome":"completed|partial|failed"}
 * {"action":"transfer","event":"error","code":-33,"error_code":"WIFI_CONNECT_FAILED","detail":"…"}
 * {"action":"transfer","event":"cancelled","synced":N,"total":N}
 * @endverbatim
 *   - Progress milestones (state.percent): save network 5 → enable hotspot 10 → credentials 15 → connect hotspot
 *     25 → network ready 35 → FTP connect 40 → scan 55 → compare 60 → per-file 60→100 evenly divided
 *     (advanced per byte inside RETR with throttling);
 *   - File-level failure semantics: a single file failure (FTP_RETR_FAILED / DECODE_FAILED /
 *     TRANSFER_ERROR) is reported with a `file` event ok:false + error_code and counted in
 *     `completed.failed_files` (partial failure still ends with completed, outcome="partial");
 *     when all files fail, completed is still emitted, but outcome="failed" (the host recorder maps this to error);
 *     the top-level `error` event is only used for stage-level failures (0x9C/credentials/association/FTP connect/listing/system errors);
 *   - Final ordering: state(completed|error|cancelled) → corresponding terminal event → finally cleanup
 *     → state(done) (the host should suppress done to avoid a duplicate terminal state);
 *   - prepared.files metadata (Plan 05 contract): `wav_name` is the output name,
 *     `full_path` is the remote path (for wired, the local source path), `modified` is
 *     `MM-DD HH:MM` (empty string when no time information), `synced` indicates an incremental skip;
 *   - error_code strings correspond to error codes: -30 → FTP_CONNECT_FAILED / FTP_LIST_FAILED /
 *     PREPARE_EXPIRED / DISCONNECTED / TRANSFER_ERROR
 *     (file-level FTP_RETR_FAILED / DECODE_FAILED are reported with the file event);
 *     -33 → WIFI_CONNECT_FAILED / WIFI_NO_IP / FTP_ENABLE_FAILED;
 *     -13 → INVALID_SOURCE (invalid wired directory) / INVALID_PARAMETER (other parameters);
 *     -28 / -21 have no dedicated string (empty string).
 *
 * metadata.json (the SDK is the sole writer of devices.files / last_sync / pending_deletes):
 * `{"devices":{addr:{"last_sync":ISO,"files":{wav:{"opus_name","size","synced_at"}},
 * "pending_deletes":[opus_name]}}}`; unknown fields are preserved as-is (host fields such as pending_unsynced
 * are maintained by the host). Saved atomically as "temporary file in the same directory + rename".
 *
 * Threading model and lifecycle:
 *   - Handle is not thread-safe: do not call the same handle concurrently from multiple threads; status / notify_* / metadata
 *     read-only APIs lock internally and may be called from any thread;
 *   - Event-triggering threads: worker pipeline events are triggered synchronously on the library's internal `mspeech-transfer` worker thread;
 *     the only exception—the three start error events busy (-28) / detached (-30) / wifi missing dm (-13)
 *     are triggered synchronously on the **calling thread**; callbacks should return quickly;
 *   - Callback implementations must not panic: if a callback is written in Rust and panics, under the `extern "C"` ABI the panic
 *     cannot be caught by the library's catch_unwind / FFI fallback and will abort the process directly; the host should
 *     catch_unwind itself inside the callback or remain panic-free. Only panics in the library's own code are caught (worker
 *     state reclamation / FFI boundary -99);
 *   - start only transitions Idle → Running; repeated start while Running → -28; cancel is only valid
 *     while Running (Idle → -21); status can be called in any state (no task → `{}`);
 *   - destroy has single-use semantics: while Running, cancel first and join with a timeout (10s, aligned with the host's
 *     `CANCELLED_TASK_RESTART_WAIT`); a timeout is an abnormal path,
 *     the handle is marked detached—start is then rejected (-30, message contains "handle unusable"),
 *     destroy can still be called safely; after destruction the handle becomes invalid immediately, and further use is undefined behavior;
 *   - Calling cancel / destroy from within a callback is **forbidden** (call from the host thread when you need to stop).
 *
 * dm handle: create accepts an MSpeechDmHandle* already held by the host (may be NULL);
 * when NULL, wired mode still works (no device commands, MSPEECH_SDK_DIR not required),
 * WiFi mode start returns an invalid-parameter error (-13, message notes that a dm handle is required), and the 0x9D query is also -13.
 * transfer does not create a device-manager itself (to avoid the BLE process-level single instance).
 * Symbol loading prefers the image already loaded in the process (dlsym RTLD_DEFAULT / GetProcAddress on the main module),
 * so embedding the `mspeech_device` domain library does not dlopen a second image; falls back to MSPEECH_SDK_DIR when missing.
 *
 * Default device FTP constants (overridable via config): host 192.168.0.1, port 21,
 * user "FTPX", password "12345678"; both control and data connections bind the local address in the device subnet as the source.
 *
 * Permissions and system prompts:
 *   - Device hotspot association is performed by the platform layer (CoreWLAN preferred, networksetup/osascript fallback);
 *     when WiFi is off, the fallback path may show a system administrator authorization dialog—if the user declines → -33, without retry;
 *   - This library has no PCM/audio API (unlike capture: fast transfer is JSON event-driven) and does not request screen
 *     recording/microphone permissions; wired mode triggers no system authorization.
 */

#ifndef MSPEECH_TRANSFER_H
#define MSPEECH_TRANSFER_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Transfer event callback (registered by create).
 * @param event_json Event payload (UTF-8 JSON + NUL): {"action":"transfer",...},
 *                   shape see the "Event JSON" section in the file header; the pointer is valid only during this callback.
 * @param user user_data passed at creation (may be NULL).
 */
typedef void (*MspeechTransferEventCallback)(const char *event_json, void *user);

/**
 * @brief Returns the ABI version number.
 * @return Always returns 2 (the signatures/semantics of the 8 ABI 1 symbols remain unchanged).
 */
int32_t mspeech_transfer_abi_version(void);

/**
 * @brief Reads the most recent error text (UTF-8, NUL-terminated).
 * @param buf Output buffer; must not be NULL when len > 0.
 * @param len Buffer size in bytes.
 * @return Number of bytes written (excluding the trailing NUL); returns MSPEECH_ERR_INVALID_PARAMETER(-13) on invalid parameters.
 */
int32_t mspeech_transfer_last_error(char *buf, int32_t len);

/**
 * @brief Creates a transfer handle (pure in-memory operation, does not start a transfer).
 *
 * @param dm_handle Host device-manager handle (MSpeechDmHandle*, may be NULL;
 *                  when NULL, wired mode still works and WiFi mode start returns -13).
 * @param cb Event callback; must not be NULL (NULL → -13); must remain valid until destroy.
 * @param user User context passed through to the callback; may be NULL.
 * @param out_handle Output handle; must not be NULL; set to NULL on failure.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) on invalid parameters;
 *         returns MSPEECH_ERR_UNSUPPORTED(-26) on platforms other than macOS/Windows (also writes NULL).
 */
int32_t mspeech_transfer_create(void *dm_handle, MspeechTransferEventCallback cb, void *user,
                                void **out_handle);

/**
 * @brief Starts a transfer (one task per handle; config_json determines mode and parameters).
 *
 * @param handle Handle returned by mspeech_transfer_create.
 * @param config_json Configuration JSON (shape see file header); NULL / empty string / invalid → -13.
 * @return 0 started (the worker runs asynchronously; progress is reported via the event callback);
 *         MSPEECH_ERR_INVALID_PARAMETER(-13) invalid handle/config (including wifi without a dm handle);
 *         MSPEECH_ERR_BUSY(-28) a task is already running;
 *         MSPEECH_ERR_CLOUD_ERROR(-30) detached handle (message contains "handle unusable");
 *         returns -26 on platforms other than macOS/Windows.
 *
 * The three kinds of error events—busy (-28) / detached (-30) / wifi missing dm (-13)—are dispatched
 * synchronously on the **calling thread** before returning; other failures are reported asynchronously via worker-thread events.
 */
/* Additive ABI2: continue a prepared session; files_json=NULL selects all pending files. */
int32_t mspeech_transfer_continue(void *handle, const char *files_json);

int32_t mspeech_transfer_start(void *handle, const char *config_json);

/**
 * @brief Cancels the current task (cooperative cancellation).
 *
 * Waiting stages (0x9C/credentials/association/WiFi ready) exit immediately; FTP downloads exit at 8 KiB granularity
 * (polled every ≤200ms); after cancellation, cancelled and state(cancelled/done) are dispatched, finally cleanup
 * runs as usual, and incomplete `.part` files are reset per contract.
 *
 * @param handle Handle.
 * @return 0 cancellation flag set; MSPEECH_ERR_NOT_STARTED(-21) no task is running;
 *         MSPEECH_ERR_INVALID_PARAMETER(-13) handle is NULL; returns -26 on platforms other than macOS/Windows.
 */
int32_t mspeech_transfer_cancel(void *handle);

/**
 * @brief Queries the current task snapshot JSON (no task → empty object `{}`; callable from any thread).
 *
 * @verbatim
 * {"status":"…","progress":60,"percent":60.5,"phase":"syncing","message":"…","current_file":"…","total":N,"total_files":N,"synced":N,"synced_files":N,"error_code":"…","error_detail":"…","failed_files":["…"],"bytes_done":N,"bytes_total":N}
 * @endverbatim
 *
 * @return 0 on success; -13 invalid parameters; -25 insufficient capacity (even including the trailing NUL; no bytes are written);
 *         returns -26 on platforms other than macOS/Windows.
 */
int32_t mspeech_transfer_status(void *handle, char *out_json, int32_t out_len);

/**
 * @brief Destroys the transfer handle (single-use semantics; the handle becomes invalid immediately after destruction, and further use is undefined behavior).
 *
 * While Running, cancel first and join with a timeout (10s, aligned with the host's post-cancel restart wait; on timeout it is marked
 * detached and still released safely).
 *
 * @return 0 on success; -13 handle is NULL; returns -26 on platforms other than macOS/Windows.
 */
int32_t mspeech_transfer_destroy(void *handle);

/**
 * @brief Forwards a device action (called by the host when it receives dm ACTION_SET_FTP_TRANSFER (0x9C)).
 *
 * When action == 0x9C and addr matches the current task: value == 1 → wakes the hotspot-ready wait as success;
 * **any value other than 1 → wakes it immediately as failure** (the engine concludes with FTP_ENABLE_FAILED and no longer ignores it).
 * This symbol is equivalent to command_id=0 (legacy for old protocols/old dm); if the current task is waiting for an enable ACK with
 * a command_id, late/unrelated receipts are ignored; use
 * mspeech_transfer_notify_device_action_correlated() instead.
 * Other actions or a non-matching addr (including no task) → only logged and returns 0.
 *
 * @return 0 on success (including ignored); -13 handle/addr is NULL; returns -26 on platforms other than macOS/Windows.
 */
int32_t mspeech_transfer_notify_device_action(void *handle, const char *addr, int32_t action,
                                              int32_t value);

/**
 * @brief Forwards a device action with command_id (0x9C ACK correlation; symbol added in ABI 2).
 *
 * Same addr/action/value semantics as mspeech_transfer_notify_device_action, but it only wakes
 * when command_id matches the expectation of the current enable command; command_id=0 follows the legacy
 * semantics of old protocols/old dm (only matches uncorrelated receipts). Old disable ACKs / late ACKs from other sessions are ignored.
 * The old symbol is equivalent to command_id=0.
 *
 * @return 0 on success (including ignored); -13 handle/addr is NULL; returns -26 on platforms other than macOS/Windows.
 */
int32_t mspeech_transfer_notify_device_action_correlated(void *handle, const char *addr,
                                                         int32_t action, int32_t value,
                                                         uint32_t command_id);

/**
 * @brief Device offline/hotplug: when addr matches the current task, aborts the 0x9C wait and concludes with failure.
 *
 * @return 0 on success (including ignored); -13 handle/addr is NULL; returns -26 on platforms other than macOS/Windows.
 */
int32_t mspeech_transfer_notify_device_disconnected(void *handle, const char *addr);

/**
 * @brief Query fast transfer capability JSON: {"has_wifi":bool,"interface":"en1"|null}.
 *
 * @return 0 on success; -13 invalid argument; -25 insufficient capacity (zero writes); returns -26 on non-macOS/Windows.
 */
int32_t mspeech_transfer_capability(char *out_json, int32_t out_len);

/**
 * @brief Query the number of unsynced files on the device (0x9D): register waiter → send dm query → wait for ack;
 *        on timeout writes 0 (same convention as host).
 *
 * @param handle Handle (must pass the dm handle at create).
 * @param addr Device address.
 * @param timeout_ms Maximum wait for ack (milliseconds, >=0).
 * @param out_count Output count.
 * @return 0 on success (timeout also returns 0 with count 0); -13 invalid argument/dm handle missing;
 *        if the dm send fails, its error code is returned; returns -26 on non-macOS/Windows.
 */
int32_t mspeech_transfer_query_unsynced_count(void *handle, const char *addr, int32_t timeout_ms,
                                              int64_t *out_count);

/**
 * @brief Device 0x9D unsynced file count ack: wake all waiters for this addr; drop if there are no waiters.
 *
 * @return 0 on success; -13 handle/addr is NULL; returns -26 on non-macOS/Windows.
 */
int32_t mspeech_transfer_notify_unsynced_count(void *handle, const char *addr, int64_t count);

/**
 * @brief Locally delete a synced WAV: remove the metadata `files` entry and write to this device's
 *        `pending_deletes` (remote DELE is sent on the next sync).
 *
 * On hit outputs {"device_addr":"…","opus_name":"…"}; on miss outputs {}.
 *
 * @return 0 on success; -13 invalid argument; -25 output buffer too small (zero writes); returns -26 on non-macOS/Windows.
 */
int32_t mspeech_transfer_mark_deleted_local(void *handle, const char *wav_name, char *out_json,
                                            int32_t out_len);

/**
 * @brief JSON array of synced WAV names across all devices (sorted): ["a.wav","b.wav"].
 *
 * @return 0 on success; -13 invalid argument; -25 insufficient capacity (zero writes); returns -26 on non-macOS/Windows.
 */
int32_t mspeech_transfer_synced_names(void *handle, char *out_json, int32_t out_len);

/**
 * @brief Whether the specified device has recorded a given WAV (writes 1/0).
 *
 * @return 0 on success; -13 invalid argument; returns -26 on non-macOS/Windows.
 */
int32_t mspeech_transfer_is_synced(void *handle, const char *addr, const char *wav_name,
                                   int32_t *out_synced);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_TRANSFER_H */
