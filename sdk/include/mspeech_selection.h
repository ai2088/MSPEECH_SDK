/**
 * @file mspeech_selection.h
 * @brief libmspeech_selection (mspeech-selection) C ABI: text selection capture and global monitoring
 *        (macOS / Windows; other platforms are stubs returning -26).
 *
 * Capability interfaces:
 *   - Capture: mspeech_selection_get_text (macOS: AX → clipboard fallback; main-thread dispatch is handled inside the library
 *     and completes there; Windows: UIA TextPattern → WM_COPY → Ctrl+Insert → Ctrl+C four-stage fallback chain);
 *   - Editability: mspeech_selection_is_focused_element_editable (focused element 1/0/-1);
 *   - AX selection range: mspeech_selection_record_focus_range / restore_focus_range
 *     (macOS only: on selection, back up the focused element + kAXSelectedTextRange; before replacement, write it back and read it back to confirm,
 *     so input fields such as WeChat that clear the selection when they lose key focus can restore the selected state);
 *   - Monitoring: mspeech_selection_monitor_create / start / stop / destroy (global events determine
 *     selection gestures; events are delivered via callback), plus mspeech_selection_monitor_set_mouse_callback /
 *     mspeech_selection_monitor_set_mouse_move_enabled (raw mouse events);
 *   - Permissions: mspeech_selection_check_permissions.
 *
 * Return values are uniformly int32 error codes: 0 success, negative failure (see mspeech_errors.h);
 * Failure reasons can be read via mspeech_selection_last_error(). Error codes actually used by this library:
 *   -13 invalid parameter (NULL handle/callback/output buffer, negative length);
 *   -21 invalid state (stop while the handle is not monitoring; AX selection record has no focused element/no selection; restore has no backup);
 *   -25 output buffer too small (including trailing NUL; no bytes written);
 *   -26 unsupported platform (on non-macOS/Windows all capability interfaces short-circuit; the message is readable);
 *   -28 busy (the handle is already monitoring, or the process-wide single monitor is occupied by another handle);
 *   -30 system call failed (macOS main-thread dispatch failed / monitoring start failed when permissions are complete; Windows hook installation failed);
 *   -33 insufficient permissions (macOS only: missing Accessibility / Input Monitoring caused monitoring start to fail);
 *   -99 FFI boundary panic fallback.
 *
 * Permission notes:
 *   - macOS (System Settings → Privacy & Security): Accessibility is required for AX capture and global event
 *     monitoring; when unauthorized, monitor_start returns -33, but get_text still attempts the clipboard fallback
 *     (simulating Cmd+C, with limited effect); Input Monitoring is required for keyboard events,
 *     and **takes effect only after restarting the app once granted**;
 *   - Windows: no TCC-style permission gating; check_permissions always returns true/true;
 *     the WM_COPY / SendInput fallback chain may be blocked by the target application (this is application behavior, not an error).
 *
 * Threading model:
 *   - Callback threads differ by platform: on macOS both selection events and raw mouse events are on the **main thread (main queue)**;
 *     on Windows the selection callback runs on the library's capture thread (UIA capture usually takes tens of milliseconds), and raw mouse callbacks run on
 *     the **WH_MOUSE_LL hook thread** — callbacks should all return quickly; do not block or re-enter monitoring/capture interfaces;
 *     blocking in a Windows hook-thread callback slows down system-wide mouse input;
 *   - get_text: on macOS the main-thread dispatch is done inside the library (the host must pump the main run loop periodically, otherwise dispatch
 *     times out (10s) → -30; timeout only abandons waiting and does not guarantee a late closure has not executed); on Windows it runs on the calling thread
 *     directly (including UIA COM calls, which may block for hundreds of milliseconds);
 *   - is_focused_element_editable: macOS main-thread dispatch semantics are the same as get_text (10s timeout → -30);
 *     on Windows it runs directly on the calling thread;
 *   - Handles are not thread-safe: do not use the same handle concurrently across threads;
 *   - stop clears the selection/mouse callback registrations before returning: after it returns, no host callbacks fire until the next start;
 *     monitor_destroy should be called on the main thread, after stop (single-use semantics: the handle becomes invalid immediately after destruction,
 *     and using it again is undefined behavior); on Windows, stop blocks until the hook thread exits;
 *   - Process-wide single monitor: only one Running handle is allowed per process at a time (starting a second handle → -28).
 *
 * get_text output JSON (written on success, NUL-terminated):
 * @verbatim
 * {"text":"...",
 *  "bounds":{"start_top_x":... ,"start_top_y":... ,"end_bottom_x":... ,"end_bottom_y":...},
 *  "editable":1/0/-1,"bundle_id":"...","detect_type":0,"method":0}
 * @endverbatim
 * editable: 1 editable / 0 read-only / -1 unknown; synchronous capture has no gesture information, so detect_type and
 * method are fixed at 0 (only monitoring events carry them). bundle_id: on macOS it is the frontmost app's bundle id;
 * on Windows it is the frontmost process's executable file name (lowercase, e.g. "notepad.exe"; empty string if the query fails).
 *
 * Monitoring event JSON (callback event_json parameter, valid only during this callback):
 * @verbatim
 * {"action":"selection","text":"...","bundle_id":"...",
 *  "start_top_x":...,"start_top_y":...,"end_bottom_x":...,"end_bottom_y":...,
 *  "detect_type":N,"pos_level":N,"method":N}
 * @endverbatim
 * Events are delivered as-is (no filtering by frontmost bundle). Field contract (identical on macOS / Windows):
 *   - detect_type: 1 drag / 2 double-click / 3 Shift+click; 0 for synchronous capture;
 *   - method: 11 UIA (counterpart of macOS AX API) / 99 clipboard chain; 0 for synchronous capture;
 *   - pos_level: 1 mouse only / 3 full selection (drag hit bounds); 0 when there is no gesture.
 * Windows gesture detection: drag ≥8px (same window, window not moved, <8s), double-click within the system double-click time window,
 * or a click with only Shift held; when bounds are unavailable, a 100×20 virtual bounding box is constructed from the mouse position; for UIA multi-selection,
 * the rectangle is the union of each range's enclosing element (uiautomation 0.24 does not expose GetBoundingRectangles);
 * 1s cooldown + text deduplication.
 *
 * Raw mouse events (monitor_set_mouse_callback callback parameters):
 *   - event_type: 1 down / 2 up / 3 drag / 4 move / 5 scroll;
 *   - x / y: screen coordinates (top-left origin); button: 0 left / 1 right / 2 middle, -1 for move and scroll;
 *   - flags: platform-native bits (macOS CGEventFlags; Windows low-level hook flags, LLMHF_*),
 *     cross-platform consistency is not guaranteed;
 *   - 4=move is disabled by default; a non-zero monitor_set_mouse_move_enabled enables it; down/up/drag/scroll
 *     are not affected by this switch;
 *   - Callback thread: macOS main thread (main queue), Windows WH_MOUSE_LL hook thread (**must not block**);
 *   - Registrations are cleared before stop / destroy: no callbacks after stop returns, until the next start.
 *
 * check_permissions output JSON (written on success, NUL-terminated):
 * @verbatim
 * {"accessibility":true|false,"input_monitoring":true|false}
 * @endverbatim
 * input_monitoring takes effect only after restarting the app once granted (macOS; see "Permission notes" above); on Windows it is always true/true.
 */

#ifndef MSPEECH_SELECTION_H
#define MSPEECH_SELECTION_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Selection event callback (registered by monitor_create).
 * @param event_json Event payload (UTF-8 JSON + NUL): {"action":"selection",...};
 *                    the pointer is valid only during this callback; the callback thread differs by platform: macOS main thread (main queue),
 *                   Windows library capture thread (see the threading model at the top of the file); return quickly.
 * @param user user_data passed at creation (may be NULL).
 */
typedef void (*MspeechSelectionEventCallback)(const char *event_json, void *user);

/**
 * @brief Raw mouse event callback (registered by monitor_set_mouse_callback).
 * @param event_type 1 down / 2 up / 3 drag / 4 move / 5 scroll.
 * @param x, y Screen coordinates (top-left origin).
 * @param button 0 left / 1 right / 2 middle; -1 for move and scroll.
 * @param flags Platform-native bits (macOS CGEventFlags; Windows low-level hook flags); cross-platform consistency is not guaranteed.
 * @param user user_data passed at registration (may be NULL).
 * Callback thread: macOS main thread (main queue); Windows WH_MOUSE_LL hook thread — return quickly,
 * and do not block or re-enter monitoring/capture interfaces.
 */
typedef void (*MspeechSelectionMouseCallback)(int32_t event_type, double x, double y,
                                              int32_t button, int32_t flags, void *user);

/**
 * @brief Returns the ABI version number.
 * @return Always returns 2.
 */
int32_t mspeech_selection_abi_version(void);

/**
 * @brief Reads the most recent error text (UTF-8, NUL-terminated).
 * @param buf Output buffer; must not be NULL when len > 0.
 * @param len Buffer size in bytes.
 * @return Number of bytes written (excluding the trailing NUL); returns MSPEECH_ERR_INVALID_PARAMETER(-13) on invalid parameters.
 */
int32_t mspeech_selection_last_error(char *buf, int32_t len);

/**
 * @brief Synchronous capture (macOS: AX → clipboard fallback; main-thread dispatch done inside the library, 10s timeout;
 *        Windows: UIA → WM_COPY → Ctrl+Insert → Ctrl+C, executed directly on the calling thread).
 *
 * Output JSON (written on success, NUL-terminated):
 * @verbatim
 * {"text":"...",
 *  "bounds":{"start_top_x":... ,"start_top_y":... ,"end_bottom_x":... ,"end_bottom_y":...},
 *  "editable":1/0/-1,"bundle_id":"...","detect_type":0,"method":0}
 * @endverbatim
 * When there is no selected text, text is an empty string and 0 is returned (not an error).
 *
 * NULL / negative length is validated before dispatch (-13), so invalid requests do not wait for the 10s timeout.
 *
 * @param out_json Output buffer; must not be NULL; NUL-terminated on success.
 * @param out_len Buffer size in bytes; out_len == 0 is treated as buffer too small (-25); negative values are treated as invalid parameter (-13).
 * @return 0 success (including no selected text); -13 out_json is NULL / out_len < 0;
 *         MSPEECH_ERR_BUFFER_TOO_SMALL(-25) the buffer cannot hold "JSON + trailing NUL" (zero bytes written);
 *         -26 unsupported platform; -30 main-thread dispatch failed (timeout / panic / dispatch unavailable).
 */
int32_t mspeech_selection_get_text(char *out_json, int32_t out_len);

/**
 * @brief Checks whether the current focused element is editable (1 editable / 0 read-only / -1 unknown).
 *
 * macOS: AX traversal is dispatched to the main thread (the host must pump the main run loop; 10s timeout → -30);
 * Windows: detects the focused control directly on the calling thread (class name + read-only style bit).
 * -1 (unknown) is a valid output value, and the function returns 0.
 *
 * @param out_editable Output editability state; must not be NULL.
 * @return 0 success (*out_editable ∈ {-1,0,1}); -13 out_editable is NULL;
 *         -26 unsupported platform; -30 main-thread dispatch failed (timeout / dispatch unavailable).
 */
int32_t mspeech_selection_is_focused_element_editable(int32_t *out_editable);

/**
 * @brief Records the AX selection range of the current focused element (macOS only).
 *
 * Called when a selection is made (the source app still holds the selection); saves AXUIElementRef (+1 reference) and
 * kAXSelectedTextRange; the replacement flow calls
 * mspeech_selection_restore_focus_range to write it back after the source app is reactivated, fixing input fields such as WeChat that clear the selection when they lose key focus
 * and thereby degrade paste into insertion at the cursor. Main-thread dispatch is done inside the library (2s timeout → -30);
 * when a new record overwrites the old one, the old element reference is released.
 *
 * @return 0 success; -21 no focused element / the focused element has no AXSelectedTextRange or the selection is empty;
 *         -26 unsupported platform; -30 main-thread dispatch failed; -33 Accessibility not authorized.
 */
int32_t mspeech_selection_record_focus_range(void);

/**
 * @brief Restores the focused element's selection using the most recently recorded range (macOS only).
 *
 * Sets AXFocused=true first, then writes AXSelectedTextRange and reads it back to confirm a match; after a successful restore,
 * the backup is retained, allowing the caller to retry while polling. Returns -21 when there is no backup.
 *
 * @return 0 success; -21 no recorded selection range; -26 unsupported platform;
 *         -30 write failed or read-back mismatch; -33 Accessibility not authorized.
 */
int32_t mspeech_selection_restore_focus_range(void);

/**
 * @brief Creates a monitoring handle (pure in-memory operation; does not start monitoring).
 *
 * @param cb Event callback; must not be NULL (NULL → -13); must remain valid until destroy.
 * @param user user_data passed through to the callback; may be NULL.
 * @param out_handle Output handle; must not be NULL; set to NULL on failure.
 * @return 0 success; -13 cb / out_handle is NULL; -26 unsupported platform.
 */
int32_t mspeech_selection_monitor_create(MspeechSelectionEventCallback cb, void *user,
                                         void **out_handle);

/**
 * @brief Starts global monitoring (permission-aware; selection event callbacks fire on the main thread's main queue).
 *
 * Process-wide single monitor: only one Running handle per process at a time; if this handle is already monitoring or another handle
 * occupies it, -28. Missing Accessibility or Input Monitoring permission → -33; if both permissions are granted but startup still fails
 * (native already running / tap creation failed) → -30.
 *
 * Raw mouse callbacks (if registered) fire while monitoring is Running: macOS main thread (main queue);
 * Windows WH_MOUSE_LL hook thread (see monitor_set_mouse_callback).
 *
 * @param handle Handle created by monitor_create and not yet destroyed; must not be NULL.
 * @return 0 success; -13 handle is NULL; -26 unsupported platform; -28 busy;
 *         -30 permissions granted but startup failed; -33 Accessibility or Input Monitoring permission missing.
 */
int32_t mspeech_selection_monitor_start(void *handle);

/**
 * @brief Registers/clears the raw mouse event callback (NULL cb clears it).
 *
 * The callback fires only while monitoring is Running; may be called after create, before start, or while Running.
 * down/up/drag/scroll are deliverable by default; 4=move must be enabled via
 * mspeech_selection_monitor_set_mouse_move_enabled.
 *
 * Windows callbacks fire on the WH_MOUSE_LL hook thread and **must not block** (blocking slows down system-wide mouse
 * input); macOS callbacks are on the main thread (main queue). Registrations are cleared before stop/destroy; after stop returns,
 * no callbacks occur until the next start.
 *
 * @param handle Handle created by monitor_create and not yet destroyed; must not be NULL.
 * @param cb Callback; NULL means clear the registration.
 * @param user user_data passed through to the callback; may be NULL; must remain valid until the registration is cleared or destroy is called.
 * @return 0 success; -13 handle is NULL; -26 unsupported platform.
 */
int32_t mspeech_selection_monitor_set_mouse_callback(void *handle,
                                                     MspeechSelectionMouseCallback cb,
                                                     void *user);

/**
 * @brief Enable/disable raw mouse 4=move events (non-zero enables; disabled by default).
 *
 * down/up/drag/scroll are unaffected by this switch. Read immediately by the Windows hook thread;
 * macOS updates the native switch synchronously. May be called after create, before start, or while Running.
 *
 * @param handle Handle created by monitor_create and not yet destroyed; must not be NULL.
 * @param enabled 0 disables, non-zero enables.
 * @return 0 on success; -13 handle is NULL; -26 platform not supported.
 */
int32_t mspeech_selection_monitor_set_mouse_move_enabled(void *handle, int32_t enabled);

/**
 * @brief Stop global monitoring (blocks until the background native thread exits).
 *
 * Clears selection/mouse callback registrations before returning: no host callbacks fire after return until the next start.
 *
 * @param handle Handle created by monitor_create and not yet destroyed; must not be NULL.
 * @return 0 on success; -13 handle is NULL; -21 handle is not monitoring; -26 platform not supported.
 */
int32_t mspeech_selection_monitor_stop(void *handle);

/**
 * @brief Destroy the monitoring handle (single-shot semantics: the handle becomes invalid immediately after destruction, and any further use is undefined behavior).
 *
 * If running, monitoring is stopped automatically first (and selection/mouse callback registrations are cleared); it is recommended to call on the main thread, after monitor_stop
 * (see "Thread Model" at the top of the file).
 *
 * @param handle Handle created by monitor_create and not yet destroyed; must not be NULL.
 * @return 0 on success; -13 handle is NULL; -26 platform not supported.
 */
int32_t mspeech_selection_monitor_destroy(void *handle);

/**
 * @brief Query permission status (callable from any thread, not dispatched through the main thread).
 *
 * Outputs JSON (written on success, NUL-terminated):
 * @verbatim
 * {"accessibility":true|false,"input_monitoring":true|false}
 * @endverbatim
 * input_monitoring takes effect only after the application is restarted (see "Permission Notes" at the top of the file).
 *
 * @param out_json Output buffer; must not be NULL, NUL-terminated on success.
 * @param out_len Buffer size in bytes; out_len == 0 is treated as insufficient buffer (-25); negative values are treated as invalid argument (-13).
 * @return 0 on success; -13 out_json is NULL / out_len < 0;
 *         MSPEECH_ERR_BUFFER_TOO_SMALL(-25) buffer cannot hold "JSON + trailing NUL" (zero bytes written);
 *         -26 platform not supported.
 */
int32_t mspeech_selection_check_permissions(char *out_json, int32_t out_len);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_SELECTION_H */
