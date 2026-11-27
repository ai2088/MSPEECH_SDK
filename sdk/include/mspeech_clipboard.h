/**
 * @file mspeech_clipboard.h
 * @brief libmspeech_clipboard (mspeech-clipboard) C ABI: multi-format clipboard read/write and backup/restore
 *        and text delivery (macOS / Windows; other platforms are stubs returning -26).
 *
 * Capability interfaces:
 *   - Read/write: mspeech_clipboard_write_text / write_text_verified / read_text / write_png /
 *     write_image_rgba;
 *   - Backup/restore (legacy): mspeech_clipboard_backup / restore (library-internal thread-local state, one-shot consumption);
 *   - Backup/restore (new): mspeech_clipboard_backup_create / restore_backup / backup_destroy
 *     (the backup is held by a library-internal worker thread; the handle may cross host threads and restore may be repeated);
 *   - State: mspeech_clipboard_clear / change_count;
 *   - Delivery: mspeech_clipboard_deliver_text (clipboard/Unicode dual mode + PostAction).
 *
 * Return values are uniformly int32 error codes: 0 on success, negative on failure (see mspeech_errors.h);
 * the failure reason can be read via mspeech_clipboard_last_error(). Error codes actually used by this library:
 *   -13 invalid parameter (NULL / invalid UTF-8 / invalid mode_json / negative length / invalid image size or mask);
 *   -20 invalid handle (backup handle is NULL);
 *   -25 output buffer too small (including the trailing NUL; nothing is written);
 *   -26 platform not supported (on platforms other than macOS/Windows all capability interfaces short-circuit, message readable);
 *   -30 system call failed (NSPasteboard / Win32 clipboard operations, write verification timeout, delivery chain failure);
 *   -99 FFI boundary panic catch-all.
 *
 * Platform semantic differences:
 *   - macOS: the legacy backup is a deep copy of all types in pasteboardItems[0]; backup_create of the handle API
 *     is a deep copy of **all** pasteboardItems / types; change_count is the NSPasteboard changeCount;
 *     write_png / write_image_rgba write NSPasteboardTypePNG (images have no CF_DIB/CF_BITMAP format);
 *   - Windows: backup is a multi-format deep copy (CF_UNICODETEXT / HTML Format / Rich Text Format /
 *     CF_HDROP file list / CF_DIB / registered format PNG); the legacy API and the handle API have identical semantics;
 *     change_count is GetClipboardSequenceNumber; write_png / write_image_rgba write the registered format
 *     "PNG" (some legacy applications do not read this format, which is expected); write_image_rgba can also write CF_DIB / CF_BITMAP.
 *
 * Threading model:
 *   - Except for the legacy backup / restore, all interfaces can be called from any thread (no callbacks);
 *   - The legacy backup / restore use library-internal thread-local state: they must be called in matched pairs on the same thread, and restore is one-shot;
 *   - Handle API (backup_create / restore_backup / backup_destroy): the backup is held by a library-internal dedicated worker
 *     thread; the handle can be used across host threads, restore may be called repeatedly, and destroy may be called only once;
 *     discarding the handle without destroying it leaks the worker thread;
 *   - deliver_text is a synchronous blocking call: on macOS it switches to the main thread internally to perform synthetic keystrokes (the host must periodically
 *     pump the main run loop, otherwise main-thread dispatch times out (-30; keystrokes are not guaranteed not to have been emitted)); Windows calls
 *     SendInput directly (no main-thread requirement); it includes an 80ms settle before pasting and a 50ms settle before restoring, and
 *     waits 700ms after a foreground paste in the WPS family.
 *
 * Permission dependencies:
 *   - macOS: the synthetic keystrokes of deliver_text depend on Accessibility permission; when not authorized the system
 *     may silently drop keystrokes: this function still returns 0, but the target application receives no input, and the host should guide the user to grant permission;
 *   - Windows: no authorization gate; injecting keystrokes into a target window running with administrator privileges is silently dropped by UIPI
 *     (consistent with system policy, cannot be bypassed).
 */

#ifndef MSPEECH_CLIPBOARD_H
#define MSPEECH_CLIPBOARD_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/** write_image_rgba format bit: PNG (the only image format supported on macOS).
 *  Windows writes the registered format "PNG". */
#define MSPEECH_CLIPBOARD_IMAGE_FORMAT_PNG 0x1
/** write_image_rgba format bit: Windows CF_DIB (BI_BITFIELDS + 4-color mask + top-down BGRA). */
#define MSPEECH_CLIPBOARD_IMAGE_FORMAT_CF_DIB 0x2
/** write_image_rgba format bit: Windows CF_BITMAP (HBITMAP, legacy application compatibility). */
#define MSPEECH_CLIPBOARD_IMAGE_FORMAT_CF_BITMAP 0x4

/**
 * @brief Return the ABI version number.
 * @return Always returns 2 (v2 adds write_text_verified / write_image_rgba and the three backup handle functions).
 */
int32_t mspeech_clipboard_abi_version(void);

/**
 * @brief Read the most recent error text (UTF-8, NUL-terminated).
 * @param buf output buffer; must not be NULL when len > 0.
 * @param len buffer size in bytes.
 * @return number of bytes written (excluding the trailing NUL); returns MSPEECH_ERR_INVALID_PARAMETER(-13) on invalid parameters.
 */
int32_t mspeech_clipboard_last_error(char *buf, int32_t len);

/**
 * @brief Write text to the system clipboard (macOS clearContents+setString; Windows EmptyClipboard+CF_UNICODETEXT).
 * @param text NUL-terminated UTF-8 text; must not be NULL.
 * @return 0 on success; -13 if text is NULL / not UTF-8; -26 platform not supported; -30 system call failed.
 */
int32_t mspeech_clipboard_write_text(const char *text);

/**
 * @brief Write text and verify success.
 *
 * macOS: after writing, read back every 25ms until the content matches exactly or timeout_ms is reached; the default timeout_ms=0 means
 * 20×25ms=500ms. If still mismatched on timeout, returns -30 (in some window contexts setString may silently fail to take effect).
 * Windows: SetClipboardData returns success or failure synchronously; a successful write returns 0 (timeout_ms has no effect).
 *
 * @param text NUL-terminated UTF-8 text; must not be NULL.
 * @param timeout_ms total verification wait limit (milliseconds); 0 = default 500ms; a negative value yields -13.
 * @return 0 on success; -13 if text is NULL / not UTF-8 / timeout_ms < 0; -26 platform not supported;
 *         -30 write failed or macOS read-back verification timed out.
 */
int32_t mspeech_clipboard_write_text_verified(const char *text, int32_t timeout_ms);

/**
 * @brief Read system clipboard text (UTF-8 + NUL).
 *
 * When there is no text content (empty clipboard or images only), writes an empty string and returns 0, which is not an error.
 * When the buffer is too small, guarantees zero writes (no out-of-bounds writes, no truncated output).
 *
 * @param out_text output buffer; must not be NULL; NUL-terminated on success.
 * @param out_len buffer size in bytes; out_len == 0 is treated as buffer too small (-25); a negative value is treated as an invalid parameter (-13).
 * @return 0 on success (including no text content); -13 if out_text is NULL / out_len < 0;
 *         MSPEECH_ERR_BUFFER_TOO_SMALL(-25) when the buffer cannot hold "text + trailing NUL" (zero writes);
 *         -26 platform not supported; -30 system call failed.
 */
int32_t mspeech_clipboard_read_text(char *out_text, int32_t out_len);

/**
 * @brief Write PNG image data (macOS: NSPasteboardTypePNG; Windows: registered format "PNG").
 * @param data PNG bytes; must not be NULL.
 * @param len number of bytes; must be > 0 (empty data is rejected).
 * @return 0 on success; -13 if data is NULL / len <= 0; -26 platform not supported; -30 system call failed.
 */
int32_t mspeech_clipboard_write_png(const uint8_t *data, int32_t len);

/**
 * @brief Write an RGBA image (len must equal width * height * 4).
 *
 * formats bitmask: MSPEECH_CLIPBOARD_IMAGE_FORMAT_PNG=1, CF_DIB=2, CF_BITMAP=4;
 * 0 means all. Unknown bits or a negative value → -13.
 *   - macOS: only PNG is supported; after encoding to PNG, writes NSPasteboardTypePNG (non-PNG bits are ignored);
 *   - Windows: writes CF_DIB according to the mask (BI_BITFIELDS + 4-color mask + top-down BGRA),
 *     the registered format "PNG", and CF_BITMAP (CreateBitmap, legacy application compatibility); when CF_DIB is also requested,
 *     a failure to register PNG is diagnostic only (CF_DIB is the primary format); CF_BITMAP is skipped if creation fails.
 *
 * @param rgba RGBA pixels (per pixel R,G,B,A, top-down); must not be NULL.
 * @param len number of bytes; must be > 0 and equal width*height*4.
 * @param width image width (pixels); must be > 0.
 * @param height image height (pixels); must be > 0.
 * @param formats format bitmask; 0 = all (see above).
 * @return 0 on success; -13 invalid parameter (NULL / non-positive dimensions / length mismatch / overflow / invalid mask);
 *         -26 platform not supported; -30 encoding or system call failed.
 */
int32_t mspeech_clipboard_write_image_rgba(const uint8_t *rgba, int32_t len, int32_t width,
                                           int32_t height, int32_t formats);

/**
 * @brief Back up the current clipboard (legacy interface, library-internal **thread-local** state).
 *
 * macOS performs a deep copy of all formats of pasteboardItems[0]; Windows performs a deep copy of six formats
 * (Unicode text / HTML / RTF / file list / CF_DIB / registered format PNG), overwriting the previous backup.
 * For cross-thread use or when all items must be preserved, use mspeech_clipboard_backup_create instead.
 *
 * An empty clipboard likewise sets the "backed up" flag (with empty content) and returns 0; restoring such an empty backup clears the clipboard.
 * Backup state is library-internal **thread-local**: backup / restore must be called in matched pairs on the same thread.
 *
 * @return 0 on success (including an empty clipboard); -26 platform not supported; -30 system call failed.
 */
int32_t mspeech_clipboard_backup(void);

/**
 * @brief One-shot restore of the legacy-interface backup: first clear the library state flag (reentrancy guard), then restore (macOS clearContents+writeObjects;
 *        Windows EmptyClipboard, then write each format back one by one).
 *
 * Returns 0 as a no-op when there is no backup; repeated calls after the backup has been consumed are also no-ops. On restore failure the clipboard
 * remains cleared. Must be called on the same thread as mspeech_clipboard_backup.
 *
 * @return 0 on success (including no backup); -26 platform unsupported; -30 system call failed.
 */
int32_t mspeech_clipboard_restore(void);

/**
 * @brief Create a cross-thread backup handle (a dedicated worker thread inside the library performs and owns the backup).
 *
 * macOS backs up **all** pasteboardItems and all types (not just the first item); Windows keeps the six-format deep copy.
 * On success the handle is written to *out_handle; on failure on macOS/Windows *out_handle is set to NULL
 * (on non-macOS/Windows it returns -26 directly without writing *out_handle).
 *
 * Handle semantics:
 *   - mspeech_clipboard_restore_backup may be called from any host thread;
 *   - restore_backup may be called repeatedly;
 *   - backup_destroy may only be called once; dropping the handle without destroy leaks the worker thread.
 *
 * @param out_handle Output handle slot; must not be NULL.
 * @return 0 on success; -13 out_handle is NULL; -26 platform unsupported; -30 backup failed / thread start failed.
 */
int32_t mspeech_clipboard_backup_create(void **out_handle);

/**
 * @brief Restore the backup held by a cross-thread backup handle (may be called repeatedly).
 *
 * The backup is held by the library's worker thread, so this function may be called from any host thread; on restore failure the clipboard
 * remains cleared (consistent with mspeech_clipboard_restore).
 *
 * @param handle Handle returned by mspeech_clipboard_backup_create and not yet destroyed.
 * @return 0 on success; -20 handle is NULL; -26 platform unsupported; -30 system call failed / worker has exited.
 */
int32_t mspeech_clipboard_restore_backup(void *handle);

/**
 * @brief Destroy a cross-thread backup handle: signal the worker to exit and join it.
 *
 * May only be called once; destroying the same handle twice is undefined behavior.
 *
 * @param handle Handle returned by mspeech_clipboard_backup_create.
 * @return 0 on success; -20 handle is NULL; -26 platform unsupported.
 */
int32_t mspeech_clipboard_backup_destroy(void *handle);

/**
 * @brief Clear the system clipboard (macOS clearContents; Windows EmptyClipboard).
 * @return 0 on success; -26 platform unsupported.
 */
int32_t mspeech_clipboard_clear(void);

/**
 * @brief Read the current clipboard change counter (macOS NSPasteboard changeCount /
 *        Windows GetClipboardSequenceNumber).
 *
 * Increments on every clipboard content change; used to observe the effect of writes/restores. Truncated to int32 per spec
 * (theoretical wraparound window of 2^31 changes, unreachable in practice).
 *
 * @return Non-negative counter; -26 platform unsupported (the stub cannot provide a counter).
 */
int32_t mspeech_clipboard_change_count(void);

/**
 * @brief Post text to the current foreground application (synchronous, blocking).
 *
 * mode_json schema (unknown keys ignored; defaults are mode=clipboard, post_action=none):
 * `{"mode":"clipboard|unicode","post_action":"none|enter|ctrl_enter"}`
 *   - clipboard: back up → write → write verification (macOS: read back and compare exactly; Windows: sequence number changed) → paste
 *     (macOS Cmd+V / Windows Ctrl+V) → wait 200ms (Windows: 700ms when a WPS-family app is in the foreground) →
 *     clear → restore (Windows: 50ms settle before restore; retry once after 50ms on failure);
 *     any step failing automatically falls back to unicode (the clipboard is restored before the fallback);
 *   - unicode: type character by character directly without touching the clipboard;
 *   - post_action: none / enter / ctrl_enter (Cmd+Enter on macOS, Ctrl+Enter on Windows).
 * When mode_json is NULL / an empty string / whitespace only, the default `{"mode":"clipboard","post_action":"none"}` is used.
 * When text is an empty string this is a no-op: the clipboard is not touched, no keys are emitted, post_action is not executed, and 0 is returned.
 *
 * Threading model: on macOS, synthetic keys are dispatched through the main thread (the host must pump the main run loop periodically);
 * the calling thread blocks (including the 200ms paste wait); a main-thread dispatch timeout only abandons the wait and does not guarantee that no keys were emitted.
 * Windows calls SendInput directly (no main-thread requirement); an 80ms settle precedes the paste.
 *
 * Permissions: synthetic keys on macOS require Accessibility permission; without it the system may silently drop the keys
 * (this function still returns 0, but the target application receives no input) — the host should guide the user to grant permission. Windows has no permission gate,
 * but UIPI prevents injection into elevated windows.
 *
 * @param text NUL-terminated UTF-8 text; must not be NULL.
 * @param mode_json Posting options JSON (NUL-terminated UTF-8); may be NULL / an empty string / whitespace only (all treated as defaults).
 * @return 0 on success; -13 text is NULL / not UTF-8 / mode_json is invalid;
 *         -26 platform unsupported; -30 the posting chain failed (both clipboard and Unicode fallback failed).
 */
int32_t mspeech_clipboard_deliver_text(const char *text, const char *mode_json);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_CLIPBOARD_H */
