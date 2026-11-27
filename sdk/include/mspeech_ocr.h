/**
 * @file mspeech_ocr.h
 * @brief libmspeech_ocr (mspeech-ocr) C ABI: general OCR / chat_ocr / table OCR (sync)
 *        + document OCR (async handle + streaming events + cancellation).
 *
 * Four paths (auth / signing / proxy are all resolved automatically inside the library via mspeech-spark; callers need not pass them):
 *   - mspeech_ocr_general:  single-image general recognition (base64 decode + paragraph merge + pixel coordinates);
 *   - mspeech_ocr_translate: chat_ocr per-image recognition + translation (tables returned as 2D arrays unchanged);
 *   - mspeech_ocr_table:    Tencent Cloud table OCR (exchanged via payload_hash signature, returns Excel base64
 *                            and cell coordinates; no device auth context required);
 *   - mspeech_ocr_document_*: document OCR v4 SSE page-by-page serial (async events + cancellation).
 *
 * Return values are uniformly int32 error codes: 0 success, negative failure (see mspeech_errors.h);
 * failure reasons can be read via mspeech_ocr_last_error(). Common codes:
 *   -13 invalid argument (NULL / invalid request_json / invalid image input / empty images);
 *   -20 invalid handle (NULL; destroyed handles must not be reused); -21 not running (cancel while Idle);
 *   -25 output buffer too small (including trailing NUL; writes no bytes, last_error carries the required byte count);
 *   -28 busy (previous document session not finished); -29 auth denied (spark auth failure: table signature exchange, etc.);
 *   -30 cloud failure (HTTP / parse / network);
 *   -31 auth context missing (device info such as serial_no unavailable); -12 request/wait timeout;
 *   -99 FFI boundary panic fallback.
 *   Note: -33 (insufficient permission) is reserved for platform capabilities (screen recording / accessibility, etc.); this library's cloud paths do not produce it.
 *
 * Sync interface call constraints: general/translate/table block_on the calling thread — do not call
 * inside host event callbacks (blocks the dispatch thread, stalling subsequent events and destroy), and do not call
 * inside an async runtime context (block_on panic → -99); call from a dedicated worker thread and allow for timeouts.
 *
 * document handle threading model: after create, it internally holds a control task (library-level global tokio runtime) and a dispatch
 * thread; all interfaces may be called from any thread; event callbacks are triggered on the dispatch thread, and the json pointer is only valid during
 * the current callback (parse or copy it on the spot); document_destroy() may be called from within the callback (internally deferred join
 * to prevent self-deadlock).
 *
 * document lifecycle diagram:
 * @verbatim
 *   create --0--> Idle --start--> Running --(page.../complete events)--> Idle (can start again)
 *                    |                |
 *                    | cancel         | cancel
 *                    v                v
 *                  -21              0 (asynchronously reports ERROR(code=-21), no COMPLETE)
 *
 *   destroy in any state: 0 (no further host callbacks for this handle after return; single call)
 * @endverbatim
 */

#ifndef MSPEECH_OCR_H
#define MSPEECH_OCR_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Opaque document OCR handle (created by mspeech_ocr_document_create).
 */
typedef struct MSpeechOcrHandle MSpeechOcrHandle;

/**
 * @brief Event callback (see mspeech_ocr_event_kind for kind).
 * @param kind Event type.
 * @param json Event payload (UTF-8 JSON + NUL), valid only during this callback; always JSON
 *             text (falls back to "{}" when there is no payload), never NULL.
 * @param user The user_data passed in at creation time.
 */
typedef void (*MspeechOcrEventCallback)(int32_t kind, const char *json, void *user);

/**
 * @brief Event kind (first argument of the event callback; discriminant values are frozen and must not change).
 */
typedef enum mspeech_ocr_event_kind {
    /** Log: {"action":"log","level":"debug|info|warning|error","data":"..."} (lowercase, consistent with the implementation) */
    MSPEECH_OCR_EVENT_LOG = 0,
    /** Single page done: {"action":"page","data":{"page":N(1-based),"total":N,
     *  "items":[{"text":"...","ref":"...","rect":[...]}]}} (emitted at page-stream EOF;
     *  a failed page is emitted as an empty-items page plus a subsequent LOG(level=error) detail, and later pages continue) */
    MSPEECH_OCR_EVENT_PAGE = 1,
    /** All done: {"action":"complete","data":{"pages":N}} (success path only; not emitted on cancellation) */
    MSPEECH_OCR_EVENT_COMPLETE = 2,
    /** Error (auth failure -29/-31 / cancellation -21 / overall timeout -12 / argument -13 / cloud failure -30):
     *  {"action":"error","data":"...","code":N} */
    MSPEECH_OCR_EVENT_ERROR = 3
} mspeech_ocr_event_kind;

/**
 * @brief Returns the ABI version number.
 * @return Always returns 1.
 */
int32_t mspeech_ocr_abi_version(void);

/**
 * @brief Sets the host client version (dual-track with the SDK version).
 * @param version NUL-terminated UTF-8; NULL or blank clears the override and falls back to the SDK version.
 * @return 0 success; MSPEECH_ERR_INVALID_PARAMETER(-13) invalid (>128 bytes / control characters).
 */
int32_t mspeech_ocr_set_app_version(const char *version);

/**
 * @brief Reads the most recent error text (UTF-8, NUL-terminated).
 * @param buf Output buffer; must not be NULL when len > 0.
 * @param len Buffer size in bytes.
 * @return Number of bytes written (excluding the trailing NUL); returns MSPEECH_ERR_INVALID_PARAMETER(-13) on invalid arguments.
 */
int32_t mspeech_ocr_last_error(char *buf, int32_t len);

/**
 * @brief General OCR (synchronous blocking, 20s timeout).
 *
 * request_json (NUL-terminated UTF-8):
 * @verbatim
 * {"image_base64":"<base64, optional data: prefix>",  // one of this or image_path, non-empty
 *  "image_path":"/path/to/image.png",           // local path (read after auth)
 *  "format"?: "png|jpg|gif|bmp|tiff|webp",      // detected from magic number if omitted
 *  "merge_lines"?: true}                        // default true = paragraph merge; false = visual line merge
 *                                                 (screenshot translation overlays in place, line-by-line correspondence)
 * @endverbatim
 * image_base64 strips the `data:[...],` prefix and performs strict base64 decoding (empty / invalid → -13).
 *
 * Output JSON (written on success, NUL-terminated):
 * @verbatim
 * {"text":"...","paragraphs":[{"text":"...","rect":[x1,y1,x2,y2]}],"page_size":[w,h]}
 * @endverbatim
 * The rect of paragraphs without coordinates is null (JSON null); page_size is the cloud coordinate reference page size
 * (same coordinate system as rect, may differ from the input image due to scaling/rotation); default [0,0] = not returned.
 *
 * @param request_json Request JSON (NUL-terminated UTF-8); must not be NULL.
 * @param out_json Output buffer; must not be NULL, out_len must be > 0.
 * @param out_len Buffer size in bytes.
 * @return 0 success; -13 invalid argument/encoding; -25 buffer too small (writes no bytes); -29 auth denied;
 *         -30 cloud failure; -31 auth context missing; -12 request timeout.
 */
int32_t mspeech_ocr_general(const char *request_json, char *out_json, int32_t out_len);

/**
 * @brief chat_ocr recognition + translation (synchronous blocking; serial per image, 120s timeout per image, retry when code!=0).
 *
 * request_json (NUL-terminated UTF-8):
 * @verbatim
 * {"images":[{"image_base64"|"image_path"}...],  // non-empty array; each item validated the same as general
 *  "format"?: "png|jpg|...",                     // defaults to magic-number detection (applies to all images)
 *  "t_from"?: "auto",                            // defaults to "auto"
 *  "t_to"?: "cn",                                // defaults to "cn"
 *  "context"?: {"source":"...","phone":"...",...}} // optional AI statistics/device context
 * @endverbatim
 *
 * Output JSON (written on success, NUL-terminated):
 * @verbatim
 * {"items":[{"text":...,"translate":...,"ref":...,"rect":...}],
 *  "engine":{...}?}                                // included when sent back by the cloud
 * @endverbatim
 * text/translate may be a string or a two-dimensional array (table form); rect uses normalized 999 coordinates,
 * returned as-is (the host scales by actual size).
 *
 * @param request_json Request JSON (NUL-terminated UTF-8); must not be NULL.
 * @param out_json Output buffer; must not be NULL, and out_len must be > 0.
 * @param out_len Buffer size in bytes.
 * @return 0 on success; -13 invalid parameter/encoding; -25 insufficient buffer (no bytes written); -29 authentication rejected;
 *         -30 cloud failure; -31 missing authentication context; -12 request timeout.
 */
int32_t mspeech_ocr_translate(const char *request_json, char *out_json, int32_t out_len);

/**
 * @brief Table OCR (Tencent Cloud signature proxy, synchronous blocking, 30s timeout; does not write to disk).
 *
 * The request requires a device authentication context (exchange payload_hash signature for scene=ocr_table, serial_no non-empty). request_json:
 * @verbatim
 * {"image_base64"|"image_path",   // one of the two, and non-empty (validation same as general)
 *  "format"?: "..."}              // currently ignored (detected by Tencent's side)
 * @endverbatim
 *
 * Output JSON (written on success, NUL-terminated; key order of each cells object is not guaranteed):
 * @verbatim
 * {"cells":[{"text":"...","table_index":N,"row"?:N,"col"?:N,"coord"?:[x1,y1,x2,y2]}],
 *  "excel_base64":"...","request_id":"..."}
 * @endverbatim
 *
 * @param request_json Request JSON (NUL-terminated UTF-8); must not be NULL.
 * @param out_json Output buffer; must not be NULL, and out_len must be > 0.
 * @param out_len Buffer size in bytes.
 * @return 0 on success; -13 invalid parameter/encoding (including base64 over limit); -25 insufficient buffer (no bytes written);
 *         -30 cloud failure; -12 request timeout; -29 signature exchange failed.
 */
int32_t mspeech_ocr_table(const char *request_json, char *out_json, int32_t out_len);

/**
 * @brief Create a document OCR handle.
 *
 * @param cb Event callback; must not be NULL (NULL → -13), and must remain callable until destroy.
 * @param user User context passed through to the callback; must remain valid until destroy.
 * @param out_handle Output handle; set to NULL on failure.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) if cb / out_handle is null.
 */
int32_t mspeech_ocr_document_create(MspeechOcrEventCallback cb, void *user,
                                    MSpeechOcrHandle **out_handle);

/**
 * @brief Start document OCR asynchronously (page-by-page serial v4 SSE; parses the authentication context synchronously internally, then returns immediately).
 *
 * request_json (NUL-terminated UTF-8):
 * @verbatim
 * {"images":[{"image_base64"|"image_path"}...],  // non-empty array; each item validated the same as general
 *  "format"?: "png|jpg|..."}                     // defaults to magic-number detection (applies to all images)
 * @endverbatim
 * Results are reported via PAGE/COMPLETE events (600s overall timeout; a failed page is isolated as an empty page and processing continues).
 *
 * @param handle Handle; must not be NULL.
 * @param request_json Request JSON (NUL-terminated UTF-8); must not be NULL.
 * @return 0 accepted; -13 invalid parameter; -20 invalid handle (NULL); -28 busy (repeated start while running,
 *         no authentication, no events emitted); -31 missing authentication context (concurrent ERROR event, handle remains retryable);
 *         -12 control task acknowledgment timeout.
 */
int32_t mspeech_ocr_document_start(MSpeechOcrHandle *handle, const char *request_json);

/**
 * @brief Cancel document OCR (returns immediately; the outcome is finalized asynchronously by an ERROR(code=-21) event, no COMPLETE is emitted).
 * @return 0 cancellation submitted; -20 invalid handle (NULL); -21 not running (Idle);
 *         MSPEECH_ERR_TIMEOUT(-12) control task acknowledgment timeout.
 */
int32_t mspeech_ocr_document_cancel(MSpeechOcrHandle *handle);

/**
 * @brief Release the handle (single call; may be called from within a callback, join is deferred internally).
 *
 * After it returns, no further host callbacks are triggered for this handle; when called from the callback thread, cleanup is handed off to a temporary thread.
 * @return 0 on success; MSPEECH_ERR_INVALID_HANDLE(-20) if the handle is NULL.
 */
int32_t mspeech_ocr_document_destroy(MSpeechOcrHandle *handle);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_OCR_H */
