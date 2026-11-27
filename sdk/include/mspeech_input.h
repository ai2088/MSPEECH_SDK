/**
 * @file mspeech_input.h
 * @brief libmspeech_input (mspeech-input) C ABI v2: keyboard injection + raw input monitoring
 *        (macOS / Windows; on other platforms all capability APIs short-circuit with -26).
 *
 * The 7 keyboard injection symbols from v1 keep their signatures and semantics unchanged; v2 adds the monitor lifecycle,
 * a fixed MspeechInputEvent callback and is_key_down. Mouse injection remains a later ABI stage extension.
 *
 * Return values are uniformly int32 error codes: 0 success, negative failure (see mspeech_errors.h);
 * the failure reason can be read via mspeech_input_last_error(). Error codes actually used by this library:
 *   -13 invalid argument (NULL / non-UTF-8 / unknown key name / invalid JSON / invalid direction /
 *       character press/release / Windows lock-screen combo / invalid monitor option);
 *   -20 invalid handle (NULL/invalid handle for monitor_*);
 *   -21 not started (Idle when monitor_stop is called);
 *   -25 output buffer too small (includes trailing NUL; zero writes guaranteed);
 *   -26 platform unsupported (on non-macOS/Windows all capability APIs short-circuit, message readable);
 *   -28 busy (already Running when monitor starts; set_options/destroy while Running);
 *   -30 system call failure (main-thread dispatch timeout/failure, CGEvent/hook creation failure, SendInput did not send everything);
 *   -33 insufficient permission (injection: macOS Accessibility; monitoring: macOS Accessibility +
 *       Input Monitoring);
 *   -99 FFI boundary panic fallback.
 *
 * Key name contract (case-sensitive, consistent with the host):
 *   Modifiers       Control / Ctrl / Shift / Alt / Option / Meta / Command / Cmd / Super / Win
 *   Edit/nav        Enter / Return / Tab / Space / Escape / Esc / Backspace / Delete /
 *            Home / End / PageUp / Page Up / PageDown / Page Down /
 *            Left / Right / Up / Down
 *   Function keys   F1..F20 (F21-F24 unsupported, returns -13)
 *   Media keys      VolumeUp / VolumeDown / Mute / PlayPause / NextTrack / PrevTrack /
 *                   Stop (mapped to MediaFast on macOS)
 *   Characters      any single UTF-8 character (e.g. "a", "A", "1", ";", U+4E2D)
 *
 * Platform semantics:
 *   - macOS: single keys and the final key of a combo prefer native raw keycode (Delete=117, Enter=36,
 *     Backspace=51, letters/digits/punctuation); an uppercase single character uses a temporary Shift + raw keycode
 *     to genuinely produce uppercase (D6 fix);
 *     each CGEventPost operation is dispatched synchronously through the library's internal main queue (10s timeout; executed directly when already on the main thread),
 *     the host must pump the main run loop periodically, otherwise -30 is returned (on timeout there is no guarantee the key was not emitted).
 *     Accessibility is pre-checked before injection (AXIsProcessTrusted); if unauthorized, returns -33 and does not inject.
 *     Media keys use NX_SYSDEFINED events; the final key of a combo for characters not in the raw table falls back to text input
 *     (modifiers do not apply to text events).
 *   - Windows: SendInput executes directly on the calling thread (no main-thread requirement); named keys use VK,
 *     extended keys carry KEYEVENTF_EXTENDEDKEY; single-character click uses KEYEVENTF_UNICODE;
 *     the final letter of a combo is always normalized to the lowercase physical key
 *     (Ctrl+V has the same VK as lowercase v; for uppercase, list Shift explicitly in keys).
 *     If SendInput does not send everything (UIPI/higher-integrity target window), returns -30 and does not falsely report success.
 *
 * Threading model:
 *   - Except for check_permissions, all APIs block synchronously;
 *   - A process-level injection mutex serializes all send_key/send_combo/send_text/release_all calls:
 *     combos and release_all will not interleave;
 *   - the sleep inside a combo (hold_ms) runs on the calling thread, not the main thread;
 *   - monitor callbacks execute on the SDK dispatch thread (macOS tap thread / Windows dispatch thread),
 *     must return quickly; calling monitor_stop/destroy inside the callback is forbidden (it would deadlock);
 *   - This library is not reentrant.
 *
 * Permissions:
 *   - macOS synthesized keystrokes depend on Accessibility; keyboard monitoring depends on Accessibility +
 *     Input Monitoring, mouse monitoring depends only on Accessibility. The SDK only pre-checks and does not show dialogs,
 *     the host is responsible for requesting/guiding; after granting, the app usually must be restarted to take effect;
 *   - Windows has no TCC-style gating; injection into an administrator-privileged target window is dropped by UIPI and returns -30;
 *     low-level hooks may not observe input in higher-integrity-level windows (system limitation).
 */

#ifndef MSPEECH_INPUT_H
#define MSPEECH_INPUT_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/** ABI version (return value of mspeech_input_abi_version). */
#define MSPEECH_INPUT_ABI_VERSION 2

/**
 * @brief Key direction.
 */
typedef enum mspeech_key_direction {
    /** Press + release */
    MSPEECH_KEY_CLICK = 0,
    /** Press only (named keys; characters unsupported) */
    MSPEECH_KEY_PRESS = 1,
    /** Release only (named keys; characters unsupported) */
    MSPEECH_KEY_RELEASE = 2
} mspeech_key_direction;

/**
 * @brief Returns the ABI version number.
 * @return Always returns 2 (MSPEECH_INPUT_ABI_VERSION; the 7 v1 injection symbol signatures are unchanged).
 */
int32_t mspeech_input_abi_version(void);

/**
 * @brief Reads the most recent error text (UTF-8, NUL-terminated, truncated at character boundaries).
 * @param buf Output buffer; must not be NULL when len > 0.
 * @param len Buffer size in bytes.
 * @return Number of bytes written (excluding the trailing NUL); returns -13 for invalid arguments.
 */
int32_t mspeech_input_last_error(char *buf, int32_t len);

/**
 * @brief Queries injection/monitoring permissions (no dialogs, callable from any thread).
 *
 * Output JSON (NUL-terminated):
 *   {"accessibility":"granted|denied|unknown",
 *    "input_monitoring":"granted|denied|unknown"}
 *
 * - macOS: accessibility is AXIsProcessTrusted() (true→granted, false→denied);
 *   input_monitoring is IOHIDCheckAccess(kIOHIDRequestTypeListenEvent)
 *   (granted/denied; missing symbol or unknown→unknown). Keyboard injection in this library only needs accessibility.
 * - Windows: both are always "granted" (no TCC gating).
 *
 * @param out_json Output buffer; must not be NULL (-13).
 * @param out_len Buffer size in bytes; negative value -13; if JSON + NUL does not fit, -25 with zero writes.
 * @return 0 success; -13 invalid argument; -25 buffer too small (zero writes); -26 platform unsupported.
 */
int32_t mspeech_input_check_permissions(char *out_json, int32_t out_len);

/**
 * @brief Sends a single key/single character.
 *
 * @param key NUL-terminated UTF-8; a canonical key name/alias (see the file header) or exactly one UTF-8 character.
 *            Unknown multi-character name → -13, no silent fallback to text.
 * @param direction mspeech_key_direction (0/1/2); other values → -13.
 *
 * Semantics:
 * - Single characters allow only CLICK; PRESS/RELEASE → -13;
 * - An uppercase single character (e.g. "A") genuinely types uppercase (an explicit fix relative to the host's old behavior);
 * - Named keys support PRESS/RELEASE/CLICK;
 * - macOS pre-checks Accessibility; if unauthorized → -33 and no injection;
 * - A successful PRESS registers the key so release_all can release it uniformly; CLICK leaves no registration.
 *
 * @return 0 success; -13 invalid argument; -26 platform unsupported; -30 system/dispatch failure;
 *         -33 insufficient permission; -99 panic fallback.
 */
int32_t mspeech_input_send_key(const char *key, int32_t direction);

/**
 * @brief Sends a key combo (process-level mutual exclusion, atomic with respect to other injection calls).
 *
 * @param combo_json NUL-terminated UTF-8 JSON:
 *   {"keys":["Control","v"],"hold_ms":20}
 *   - keys has at least 2 entries; all but the last must be modifier key names (-13);
 *   - the last entry may be a named key or a single character; ASCII letters are normalized to lowercase physical-key semantics
 *     (case-insensitive; to get uppercase, list Shift explicitly in keys);
 *   - hold_ms defaults to 20 when absent or 0; negative/non-integer → -13; unknown fields are ignored.
 *
 * Timing: modifiers PRESS in the given order → sleep(hold_ms) → last key CLICK →
 *       sleep(hold_ms) → modifiers RELEASE in reverse order.
 * Error path: already-pressed modifiers are released in reverse order on a best-effort basis; keys that fail to release stay registered,
 *           and release_all retries them. The whole combo holds the process-level injection lock and will not interleave with other injections.
 *
 * Windows exception: Meta/Command/Cmd/Super/Win + L is the OS lock-screen combo; the SDK does not inject it,
 * and returns -13; the host must keep the LockWorkStation interception. macOS has no such restriction (Cmd+L is injected normally).
 *
 * @return 0 success; -13 invalid argument/lock-screen combo; -26 platform unsupported; -30 system/dispatch failure;
 *         -33 insufficient permission; -99 panic fallback.
 */
int32_t mspeech_input_send_combo(const char *combo_json);

/**
 * @brief Types Unicode text (click-only, no modifiers).
 *
 * The empty string ("") is a no-op: no injection, no permission check, returns 0. Newline/tab are injected as Enter/Tab.
 * Used as a single-character/short-text fallback when the clipboard is unavailable; not for simulating key combos.
 *
 * @param text NUL-terminated UTF-8; must not be NULL (-13).
 * @return 0 success; -13 invalid argument; -26 platform unsupported; -30 system/dispatch failure;
 *         -33 insufficient permission; -99 panic fallback.
 */
int32_t mspeech_input_send_text(const char *text);

/**
 * @brief Release all pressed keys and residual combo modifier keys recorded by the SDK (idempotent).
 *
 * Released in reverse order; a no-op returning 0 when nothing is registered. Keys that fail to release remain registered and can be retried by calling again.
 * Only releases keys pressed and registered by the SDK itself; never force-releases keys physically held by the user.
 * The host should call this function as a fallback after any error path in a macro/combo.
 *
 * @return 0 success (including no registrations); -26 platform unsupported; -30 release failed (failed keys remain registered);
 *         -33 insufficient permission; -99 panic fallback.
 */
int32_t mspeech_input_release_all(void);

/* ===================== raw input monitor (v2) ===================== */

/** Event kind (contract §3.1). */
typedef enum mspeech_input_event_kind {
    MSPEECH_INPUT_EVENT_KEY_DOWN     = 1,
    MSPEECH_INPUT_EVENT_KEY_UP       = 2,
    MSPEECH_INPUT_EVENT_KEY_FLAGS    = 3,
    MSPEECH_INPUT_EVENT_MOUSE_DOWN   = 10,
    MSPEECH_INPUT_EVENT_MOUSE_UP     = 11,
    MSPEECH_INPUT_EVENT_MOUSE_DRAG   = 12,
    MSPEECH_INPUT_EVENT_MOUSE_MOVE   = 13,
    MSPEECH_INPUT_EVENT_MOUSE_SCROLL = 14,
    MSPEECH_INPUT_EVENT_ERROR        = 100
} mspeech_input_event_kind;

/** Modifier bits. */
#define MSPEECH_MOD_SHIFT     (1u << 0)
#define MSPEECH_MOD_CONTROL   (1u << 1)
#define MSPEECH_MOD_ALT       (1u << 2)
#define MSPEECH_MOD_META      (1u << 3)
#define MSPEECH_MOD_CAPS_LOCK (1u << 4)
#define MSPEECH_MOD_FN        (1u << 5)

/** Coordinate space: macOS logical points / Windows physical pixels. */
#define MSPEECH_COORD_LOGICAL_POINTS  0
#define MSPEECH_COORD_PHYSICAL_PIXELS 1

/** Scroll unit. */
#define MSPEECH_SCROLL_PIXELS        0
#define MSPEECH_SCROLL_LINES         1
#define MSPEECH_SCROLL_WHEEL_DETENTS 2

/**
 * @brief Fixed C event struct (field order/types are an ABI contract).
 *
 * - struct_size is always sizeof(MspeechInputEvent);
 * - is_repeat / is_injected are 0/1;
 * - timestamp_ms is monotonic milliseconds since monitor creation;
 * - key is the normalized key name (lowercase letters/digits/basic punctuation/Enter/Tab/Space/Escape/Backspace/
 *   Delete/Home/End/PageUp/PageDown/Left/Right/Up/Down/F1..F24/Shift/Control/
 *   Alt/Meta/CapsLock/media key names; unknown keys are an empty string, use key_code);
 * - text is the produced UTF-8 characters (best effort, truncated to 7 bytes + NUL);
 * - for mouse events, see coordinate_space in MSPEECH_COORD_*; for scroll events, the delta unit is given by
 *   scroll_unit (on Windows this is WHEEL_DETENTS, delta = mouseData / 120).
 */
typedef struct MspeechInputEvent {
    int32_t  struct_size;
    int32_t  kind;
    int32_t  key_code;
    int32_t  scan_code;
    int32_t  modifiers;
    int32_t  button;
    int32_t  is_repeat;
    int32_t  is_injected;
    int32_t  coordinate_space;
    int32_t  error_code;
    int32_t  scroll_unit;
    int32_t  reserved0;
    double   x;
    double   y;
    double   delta_x;
    double   delta_y;
    int64_t  native_flags;
    int64_t  timestamp_ms;
    char     key[32];
    char     text[8];
    int32_t  reserved[6];
} MspeechInputEvent;

/** Event callback: event is valid only for the duration of this callback; user is the registered pointer (may be NULL). */
typedef void (*MspeechInputEventCallback)(const MspeechInputEvent *event, void *user);

/**
 * @brief Create a monitor handle. callback must not be NULL; on failure *out_handle is set to NULL.
 *
 * Multiple handles share at most one keyboard backend and one mouse backend per process (reference counted);
 * stopping one handle does not affect the other handles.
 *
 * @return 0 success; -13 invalid argument; -26 platform unsupported.
 */
int32_t mspeech_input_monitor_create(
    MspeechInputEventCallback cb, void *user, void **out_handle);

/**
 * @brief Set monitor options (Idle only; Running/Stopping → -28).
 *
 * options_json NULL / empty string → defaults:
 * {"keyboard":{"enabled":true,"down":true,"up":true,"flags":false,
 *              "repeat":false,"injected":false},
 *  "mouse":{"enabled":true,"down":true,"up":true,"drag":true,
 *           "move":false,"scroll":true,"injected":false,
 *           "move_min_interval_ms":0}}
 *
 * injected=false drops events marked as injected by the OS and events within the SDK's own injection window;
 * repeat=false drops auto-repeat; when move_min_interval_ms>0 each handle is throttled independently
 * (no coalescing). Unknown fields are ignored; invalid JSON/values → -13.
 *
 * @return 0 success; -13 invalid argument; -20 invalid handle; -26 platform unsupported; -28 not Idle.
 */
int32_t mspeech_input_monitor_set_options(void *handle, const char *options_json);

/**
 * @brief Start monitoring. Running/Stopping → -28; insufficient permission → -33.
 *
 * macOS: tail-append listen-only taps (keyboard + mouse) on a dedicated CFRunLoop thread,
 * taps are automatically recreated/re-enabled after being disabled by the system; the EventMonitor of the selection library is not reused.
 * Windows: a dedicated hook thread installs WH_KEYBOARD_LL/WH_MOUSE_LL, always calls CallNextHookEx,
 * and only enqueues into a bounded queue; a separate dispatch thread invokes the host callback, so slow callbacks do not block the system hook.
 *
 * Known limitation: macOS NX_SYSDEFINED media key events currently do not produce monitor events (the injection side still supports
 * media keys; a future ABI extension); the text field is best effort and may be empty.
 *
 * @return 0 success; -20; -26; -28; -30; -33.
 */
int32_t mspeech_input_monitor_start(void *handle);

/**
 * @brief Stop monitoring (blocks until the handle has no in-flight callbacks; Idle → -21).
 * @return 0 success; -20; -21; -26; -28 (stopping).
 */
int32_t mspeech_input_monitor_stop(void *handle);

/**
 * @brief Destroy the listener handle (Idle only; Running/Stopping → -28; one-shot semantics).
 * @return 0 on success; -20; -26; -28.
 */
int32_t mspeech_input_monitor_destroy(void *handle);

/**
 * @brief Query whether a key is currently pressed (1 down / 0 up).
 *
 * macOS uses CGEventSourceKeyState; Windows uses GetAsyncKeyState.
 * Fallback for host hold-watch; unknown key → -13, non-desktop platform → -26.
 *
 * @return 0 on success; -13 invalid argument/unknown key; -20 none; -26 platform not supported.
 */
int32_t mspeech_input_is_key_down(const char *key, int32_t *out_down);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_INPUT_H */
