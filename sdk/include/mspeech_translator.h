/**
 * @file mspeech_translator.h
 * @brief libmspeech_translator (mspeech-translator) C ABI: language detection / machine translation / AI translation.
 *
 * This library wraps three types of cloud text translation services:
 *   - detect: language detection (synchronous blocking, 30s timeout; matches Python's "never throws" semantics);
 *   - translate_mt: machine translation (synchronous blocking, 300s timeout; segments internally and automatically);
 *   - at: AI translation (async handle + SSE streaming entry callback + cancel).
 * All authentication context (app_id / serial_no / proxy) is resolved automatically inside the library via mspeech-spark,
 * so callers do not need to pass it in.
 *
 * Return values are uniformly int32 error codes: 0 on success, negative on failure (see mspeech_errors.h);
 * failure reasons can be read via mspeech_tr_last_error(). Common codes:
 *   -13 invalid argument (NULL / out_len <= 0); -20 invalid handle; -21 not started;
 *   -25 output buffer too small (only on the write-out path after successful authentication in synchronous interfaces); -28 busy (previous session not finished);
 *   -30 cloud failure; -31 missing authentication context; -12 wait timeout; -99 FFI boundary panic fallback.
 * Note: this library never produces -29 (AUTH_FAILED; all authentication-type failures are reported as -31).
 *
 * Synchronous interface call constraints: detect/translate_mt block_on the calling thread — do not call them inside host event
 * callbacks (this blocks the dispatch thread, stalling subsequent events and destroy), and do not call them inside an async runtime context
 * (block_on panics → -99); call them on a dedicated worker thread and allow for the timeout.
 *
 * AT threading model: after at_create, the library internally holds a control task (library-level global tokio runtime) and a dispatch thread;
 * all interfaces may be called from any thread; callbacks are always triggered on the dispatch thread, and the `json` pointer is valid only during the current callback
 * (parse or copy it on the spot); at_destroy() may be called from within a callback (deferred join internally to prevent self-deadlock).
 *
 * Request injection (intentional deviation from Python): the cloud request bodies of detect/translate_mt/at uniformly inject
 * three fields: local_code + app_version + serial_no (for the server to identify the source). The current Python behavior is
 * detect carries none, MT/AT carry only serial_no. If serial_no cannot be obtained → the request is not executed and -31 is returned.
 *
 * Typical flows:
 *   detect/MT: call directly and synchronously (no handle);
 *   AT: at_create -> at_start -> (receive ENTRY/COMPLETE events) -> at_destroy
 *       (at_cancel may be called while running; no COMPLETE is sent after cancellation).
 */

#ifndef MSPEECH_TRANSLATOR_H
#define MSPEECH_TRANSLATOR_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Opaque AI translation handle (created by mspeech_tr_at_create).
 */
typedef struct MSpeechTrHandle MSpeechTrHandle;

/**
 * @brief Unified event callback.
 * @param event_type event type; see mspeech_tr_event_type for values.
 * @param json event payload (UTF-8 JSON + NUL), valid only during the current callback; always JSON
 *             text ("{}" when there is no payload), never NULL.
 * @param user the user_data passed in at creation.
 */
typedef void (*MspeechTrCallback)(int32_t event_type, const char *json, void *user);

/**
 * @brief Event types (first parameter of the unified JSON event callback).
 */
typedef enum mspeech_tr_event_type {
    /** Log: {"action":"log","level":"DEBUG|INFO|WARNING|ERROR","data":"..."} */
    MSPEECH_TR_EVENT_LOG = 0,
    /** AI translation streaming entry: {"action":"entry","data":{...see schema at end of file...}} */
    MSPEECH_TR_EVENT_ENTRY = 1,
    /** AI translation complete: {"action":"complete","data":{"dst":[...],"tokens":N}} */
    MSPEECH_TR_EVENT_COMPLETE = 2,
    /** Error: {"action":"error","data":"..."} */
    MSPEECH_TR_EVENT_ERROR = 3
} mspeech_tr_event_type;

/**
 * @brief Returns the ABI version number.
 * @return Always returns 1.
 */
int32_t mspeech_tr_abi_version(void);

/**
 * @brief Sets the host client version (dual-track with the SDK version).
 * @param version NUL-terminated UTF-8; NULL or blank clears the override and falls back to the SDK version.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) if invalid (>128 bytes / control characters).
 */
int32_t mspeech_tr_set_app_version(const char *version);

/**
 * @brief Reads the most recent error text (UTF-8, NUL-terminated).
 * @param buf output buffer; must not be NULL when len > 0.
 * @param len buffer size in bytes.
 * @return number of bytes written (excluding the trailing NUL); returns MSPEECH_ERR_INVALID_PARAMETER(-13) on invalid arguments.
 */
int32_t mspeech_tr_last_error(char *buf, int32_t len);

/**
 * @brief Language detection (synchronous blocking, 30s timeout).
 *
 * Matches Python's "never throws" semantics: on cloud failure (-30) or missing authentication (-31), out_json still writes
 * the fallback structure `{"lang":fallback_lang,"name":mapped name or "auto-detect","candidates":[]}`.
 * The authentication-failure branch precedes the buffer check, so -31 is returned even when the buffer is too small (the fallback write is ignored).
 *
 * @param text text to detect (NUL-terminated UTF-8); must not be NULL.
 * @param fallback_lang fallback language code (NUL-terminated UTF-8); must not be NULL.
 * @param out_json output buffer for the result JSON; must not be NULL.
 * @param out_len buffer size in bytes; must be > 0.
 * @return 0 on success; -13 invalid argument; -25 output buffer too small (on the write-out path after successful authentication);
 *         -30 cloud failure (including the 30s timeout); -31 missing authentication context.
 */
int32_t mspeech_tr_detect(const char *text, const char *fallback_lang, char *out_json,
                          int32_t out_len);

/**
 * @brief Machine translation (synchronous blocking, 300s timeout; internally auto-segments by newline/2000 characters).
 *
 * On failure, out_json is written with the fallback structure `{"dst":[],"translate_whole":"translate error"}`:
 * Both missing authentication (-31) and cloud failure (-30) are guaranteed to produce output.
 *
 * @param text Text to translate (NUL-terminated UTF-8); must not be NULL.
 * @param t_from Source language (NUL-terminated UTF-8); must not be NULL.
 * @param t_to Target language (NUL-terminated UTF-8); must not be NULL.
 * @param out_json Result JSON output buffer; must not be NULL.
 * @param out_len Buffer size in bytes; must be > 0.
 * @return 0 on success; -13 invalid parameter; -25 insufficient output buffer; -30 cloud failure (including 300s timeout);
 *         -31 missing authentication.
 */
int32_t mspeech_tr_translate_mt(const char *text, const char *t_from, const char *t_to,
                                char *out_json, int32_t out_len);

/**
 * @brief Create an AI translation handle.
 *
 * @param cb Event callback; must not be NULL, and must remain callable until destroy.
 * @param user User context passed through to the callback; must remain valid until destroy.
 * @param out_handle Output handle; set to NULL on failure.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) if cb/out_handle is NULL.
 */
int32_t mspeech_tr_at_create(MspeechTrCallback cb, void *user, MSpeechTrHandle **out_handle);

/**
 * @brief Start AI translation asynchronously (parses the authentication context synchronously internally, then returns immediately).
 *
 * Calling start repeatedly while running returns MSPEECH_ERR_BUSY(-28); authentication failure returns -31 and asynchronously reports an
 * ERROR event (the message contains the device serial_no). If device information is unavailable while running, -31 is returned first
 * (authentication takes precedence over the BUSY check). Results are reported via ENTRY/COMPLETE events.
 * @param handle Handle; must not be NULL.
 * @param text Text to translate (NUL-terminated UTF-8); must not be NULL.
 * @param t_from Source language; may be NULL (defaults to Chinese).
 * @param t_to Target language; may be NULL (defaults to English).
 * @return 0 on success; -13 invalid parameter (text is NULL, etc.); -20 invalid handle; -28 busy; -31 missing authentication;
 *         MSPEECH_ERR_TIMEOUT(-12) control task acknowledgment timeout.
 */
int32_t mspeech_tr_at_start(MSpeechTrHandle *handle, const char *text, const char *t_from,
                            const char *t_to);

/**
 * @brief Set the AT additional request context (source/phone/OS/device/session, etc.).
 *
 * context is a JSON object; only fills in top-level keys that do not exist in the request body. NULL or blank clears it.
 * @param handle Handle; must not be NULL.
 * @param context_json NUL-terminated JSON object; may be NULL.
 * @return 0 on success; -13 invalid parameter; -20 invalid handle.
 */
int32_t mspeech_tr_at_set_context_json(MSpeechTrHandle *handle, const char *context_json);

/**
 * @brief Cancel translation (returns immediately; the result is closed out by entry truncation / absence of COMPLETE).
 * @return 0 on success; -20 invalid handle; -21 not started yet;
 *         MSPEECH_ERR_TIMEOUT(-12) control task acknowledgment timeout.
 */
int32_t mspeech_tr_at_cancel(MSpeechTrHandle *handle);

/**
 * @brief Release the handle (single call; may be called from within a callback, with an internal deferred join).
 *
 * After it returns, no further host callbacks are triggered for this handle; when called from the callback thread, cleanup is handed off to a temporary thread.
 * @return 0 on success; MSPEECH_ERR_INVALID_HANDLE(-20) if the handle is NULL.
 */
int32_t mspeech_tr_at_destroy(MSpeechTrHandle *handle);

/*
 * ============================ Event JSON schema ============================
 * (field-by-field compatible with the Python event dictionary; the json pointer is valid only during the callback)
 *
 * LOG(0)      {"action":"log","level":"DEBUG|INFO|WARNING|ERROR","data":"..."}
 * ENTRY(1)    {"action":"entry","data":{"original_index":N,"original_text":"...",
 *                   "translate_text":"...","status":N,"index":N,"tokens":N}}
 *             status: 1 streaming intermediate segment / 2 block final state (tokens valid) /
 *             -1 error entry (status==-1 in the stream → translate_text is an equal-length "*";
 *             parse/network/HTTP error entry → translate_text is "\n");
 *             index is the item sequence number within the block,
 *             original_index is the block sequence number (consumed in block order, sorted by index within a block).
 * COMPLETE(2) {"action":"complete","data":{"dst":[{"original_position":N,
 *                   "translate_position":N,"original_index":N,"original_text":"...",
 *                   "translate_text":"..."}],"tokens":N}}
 *             Sent only on the non-cancellation path; position accumulates by Unicode code point prefix,
 *             tokens aggregates only entries with status==2 and non-zero tokens.
 * ERROR(3)    {"action":"error","data":"..."} (authentication failure/network/parse error).
 */

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_TRANSLATOR_H */
