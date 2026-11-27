/**
 * @file mspeech_voice.h
 * @brief libmspeech_voice (mspeech-voice) C ABI: IAT/AIUI/RTASR/OST cloud speech capabilities.
 *
 * This library wraps four cloud speech services and reports all results through a unified JSON event callback:
 *   - IAT: speech dictation (16k/16bit mono PCM streaming input, supports wpgs dynamic correction);
 *   - AIUI: far-field dictation/dialect scenarios (PCM binary stream sent directly + server-side dynamic correction/reconnection);
 *   - RTASR: real-time meeting transcription (PCM chunked input, word-level speaker role segmentation);
 *   - OST: audio file transcription (wav file upload + task polling).
 * All authentication context (app_id / serial_no / proxy) is resolved internally by the library via mspeech-spark,
 * so callers do not need to pass it in.
 *
 * Return values are uniformly int32 error codes: 0 for success, negative for failure (see mspeech_errors.h);
 * The failure reason can be read via mspeech_voice_last_error(). Common codes:
 *   -13 invalid parameter (NULL/invalid JSON/empty cb); -20 invalid handle; -21 not started;
 *   -28 busy (a previous asynchronous operation has not completed); -31 missing authentication context; -12 wait timeout (background continues cleanup);
 *   -99 FFI boundary panic fallback.
 *
 * Thread model: after create, the library internally holds a core thread (tokio runtime) and a dispatch thread; all APIs may be called from
 * any thread; callbacks are always triggered on the dispatch thread, and the `json` pointer is valid only during the current callback (parse or copy
 * it immediately); destroy() may be called from within a callback (internal deferred join prevents self-deadlock).
 *
 * Typical flows:
 *   IAT:  create -> start -> put_audio xN -> end -> (receive RESULT event) -> stop -> destroy
 *   AIUI: create -> start -> put_audio xN -> end -> (receive RESULT event) -> stop -> destroy
 *   RTASR: create -> start -> put_audio xN -> end -> (receive RESULT event) -> stop -> destroy
 *   OST:  create -> transcribe -> (receive PROGRESS/COMPLETE events) -> destroy
 */

#ifndef MSPEECH_VOICE_H
#define MSPEECH_VOICE_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Opaque voice handle (created by the corresponding mspeech_voice_<kind>_create).
 */
typedef struct MSpeechVoiceHandle MSpeechVoiceHandle;

/**
 * @brief Unified event callback.
 * @param event_type Event type; see mspeech_voice_event_type for values.
 * @param json Event payload (UTF-8 JSON + NUL), valid only during the current callback; always JSON
 *             text ("{}" when there is no payload), never NULL.
 * @param user The user_data passed in at creation time.
 */
typedef void (*MspeechVoiceCallback)(int32_t event_type, const char *json, void *user);

/**
 * @brief Event type (first parameter of the unified JSON event callback).
 */
typedef enum mspeech_voice_event_type {
    /** Log: {"action":"log","level":"DEBUG|INFO|WARNING|ERROR","data":"..."} */
    MSPEECH_VOICE_EVENT_LOG = 0,
    /** Recognition result: see the comment at the end of the file for the schema */
    MSPEECH_VOICE_EVENT_RESULT = 1,
    /** Error: {"action":"error","data":"..."}; OST engine errors additionally include "code" (cloud error code) */
    MSPEECH_VOICE_EVENT_ERROR = 2,
    /** Progress: {"action":"progress","progress":0..100} (OST only) */
    MSPEECH_VOICE_EVENT_PROGRESS = 3,
    /** Complete: {"action":"complete","result":{...raw OST query response...}} (OST only) */
    MSPEECH_VOICE_EVENT_COMPLETE = 4
} mspeech_voice_event_type;

/**
 * @brief Returns the ABI version number.
 * @return Always returns 1.
 */
int32_t mspeech_voice_abi_version(void);

/**
 * @brief Sets the host client version (separate from the SDK version).
 * @param version NUL-terminated UTF-8; NULL or blank clears the override and falls back to the SDK version.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) if invalid (>128 bytes/control characters).
 */
int32_t mspeech_voice_set_app_version(const char *version);

/**
 * @brief Reads the most recent error text (UTF-8, NUL-terminated).
 * @param buf Output buffer; must not be NULL when len > 0.
 * @param len Buffer size in bytes.
 * @return Number of bytes written (excluding the terminating NUL); returns MSPEECH_ERR_INVALID_PARAMETER(-13) if a parameter is invalid.
 */
int32_t mspeech_voice_last_error(char *buf, int32_t len);

/* ============================ IAT Speech Dictation ============================ */

/**
 * @brief Creates an IAT handle.
 *
 * config_json is the engine parameter JSON (defaults align with the Python constructor):
 * ```json
 * {"language":"zh_cn","accent":"mandarin","domain":"iat","scene":"iat","pd":"",
 *  "dwa":"","pcm":1,"rlang":"zh-cn","nunum":1,"punctuation_mode":0,
 *  "final_result_grace_seconds":1.5}
 * ```
 * Notes: for Mandarin with empty dwa, defaults to "wpgs" (streaming dynamic correction); other languages are forced non-streaming;
 * punctuation_mode: 0 no change / 1 strip trailing punctuation / 2 strip all punctuation / 3 convert punctuation to spaces /
 * 4 convert between Chinese and English punctuation.
 *
 * @param config_json Configuration JSON (NUL-terminated UTF-8); must not be NULL.
 * @param cb Event callback; must not be NULL and must remain callable until destroy.
 * @param user User context passed through to the callback; must remain valid until destroy.
 * @param out_handle Output handle; set to NULL on failure.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) for null pointer/invalid JSON/empty cb.
 */
int32_t mspeech_voice_iat_create(const char *config_json, MspeechVoiceCallback cb, void *user,
                                 MSpeechVoiceHandle **out_handle);

/**
 * @brief Starts an IAT session asynchronously (parses the auth context synchronously internally, then returns immediately).
 *
 * Calling start again while running returns MSPEECH_ERR_BUSY(-28); results are reported via the RESULT event.
 * @return 0 on success; -20 invalid handle; -31 missing auth context (an ERROR event is also reported).
 */
int32_t mspeech_voice_iat_start(MSpeechVoiceHandle *handle);

/**
 * @brief Copies a chunk of 16k/16bit mono PCM into the queue (returns immediately).
 *
 * Can also be called in the Idle state (the queue is cleared on start, matching Python `_clear_queue`).
 * @param data PCM bytes; must not be NULL when len > 0.
 * @param len Number of bytes.
 * @return 0 on success; -20 invalid handle; -13 negative length or null data.
 */
int32_t mspeech_voice_iat_put_audio(MSpeechVoiceHandle *handle, const uint8_t *data, int32_t len);

/**
 * @brief Ends the audio stream as a whole (equivalent to Python END_TAG); the session continues to wind down to the final result.
 * @return 0 on success; -20 invalid handle; -21 not started yet.
 */
int32_t mspeech_voice_iat_end(MSpeechVoiceHandle *handle);

/**
 * @brief Stops the session and waits for exit (15s max; on timeout, wind-down continues in the background).
 * @return 0 on success; -20 invalid handle; -21 not started yet;
 *         MSPEECH_ERR_TIMEOUT(-12) did not exit within 15s (it will still converge in the background).
 */
int32_t mspeech_voice_iat_stop(MSpeechVoiceHandle *handle);

/**
 * @brief Releases the handle (call once; can be called from within a callback, join is deferred internally).
 *
 * When called from a non-callback thread, the event dispatch thread is first terminated synchronously; after it returns, the host can safely reclaim the callback user data;
 * if the core thread does not exit within the internal `stop_wait` (15s), it is handed off for background reclamation.
 *
 * **The host must keep this library handle loaded until the process exits** (do not call FreeLibrary/dlclose):
 * the background wind-down thread still executes code inside the library; after unloading, the thread resuming execution will crash outright
 * (Windows 0xC0000005 DEP; WER records it as `*_unloaded`).
 *
 * @return 0 on success; -20 handle is NULL;
 *         MSPEECH_ERR_TIMEOUT(-12) the core thread did not exit within the time limit (it will still converge in the background,
 *         and the library must remain loaded).
 */
int32_t mspeech_voice_iat_destroy(MSpeechVoiceHandle *handle);

/* ============================ AIUI Far-Field Dictation ============================ */

/**
 * @brief Creates an AIUI handle.
 *
 * config_json is the engine parameter JSON (defaults align with the Python constructor):
 * ```json
 * {"scene":"voice","cloud_vad_eos":"2000"}
 * ```
 * Notes:
 *   - scene: scene identifier; null/blank normalizes to the default "voice" (streaming dynamic correction mode,
 *     aligned with the Assistants voice scenario); other scenarios (e.g., dialects such as "nanchang") return the whole segment as
 *     a single final result;
 *   - cloud_vad_eos: string-typed protocol field; null/empty string falls back to the default "2000" (milliseconds of silence
 *     for the sentence-break threshold); non-empty values are passed through as-is.
 *
 * @param config_json Configuration JSON (NUL-terminated UTF-8); must not be NULL.
 * @param cb Event callback; must not be NULL and must remain callable until destroy.
 * @param user User context passed through to the callback; must remain valid until destroy.
 * @param out_handle Output handle; set to NULL on failure.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) for null pointer/invalid JSON/empty cb.
 */
int32_t mspeech_voice_aiui_create(const char *config_json, MspeechVoiceCallback cb, void *user,
                                  MSpeechVoiceHandle **out_handle);

/**
 * @brief Starts an AIUI session asynchronously (parses the auth context synchronously internally, then returns immediately).
 *
 * Calling start again while running returns MSPEECH_ERR_BUSY(-28); within a single session the engine maintains the long connection itself:
 *   - the WS handshake always carries Origin: http://wsapi.xfyun.cn;
 *   - after ≥2s of inbound idle, actively sends a Ping heartbeat (when ≥2s pass with no inbound frame); any inbound frame
 *     (including Pong) renews it; 10s with no inbound frame is treated as a disconnection, silently reconnecting (about 50ms backoff);
 *   - a single connection is forcibly reconnected after 50s (rebuilt after sending the tail frame); reconnection does not interrupt accumulated results
 *     (sn/bg/ed continue across connections) until end/stop/server termination.
 * Results are reported via the RESULT event (schema is isomorphic to IAT).
 * @return 0 on success; -20 invalid handle; -31 missing auth context (an ERROR event is also reported).
 */
int32_t mspeech_voice_aiui_start(MSpeechVoiceHandle *handle);

/**
 * @brief Copies a chunk of 16k/16bit mono PCM into the queue (returns immediately).
 *
 * Semantics: each call is one frame (a single binary WS Message), sent frame by frame directly at about 15ms intervals
 * (without JSON wrapping); feed PCM chunks of about 15ms; the library does not concatenate/split.
 * Can also be called in the Idle state (the queue is cleared on start).
 * @param data PCM bytes; must not be NULL when len > 0.
 * @param len Number of bytes.
 * @return 0 on success; -20 invalid handle; -13 negative length or null data.
 */
int32_t mspeech_voice_aiui_put_audio(MSpeechVoiceHandle *handle, const uint8_t *data, int32_t len);

/**
 * @brief Ends the audio stream as a whole (sends the tail frame "--end--"); the session continues to wind down to the final result.
 * @return 0 on success; -20 invalid handle; -21 not started yet.
 */
int32_t mspeech_voice_aiui_end(MSpeechVoiceHandle *handle);

/**
 * @brief Stops the session and waits for exit (15s limit; on timeout, cleanup continues in the background).
 * @return 0 on success; -20 invalid handle; -21 not started; -12 did not exit within 15s (still converges in the background).
 */
int32_t mspeech_voice_aiui_stop(MSpeechVoiceHandle *handle);

/**
 * @brief Releases the handle (single call; may be called from within a callback, join is deferred internally).
 * @return 0 on success; MSPEECH_ERR_INVALID_HANDLE(-20) if the handle is NULL.
 */
int32_t mspeech_voice_aiui_destroy(MSpeechVoiceHandle *handle);

/* ============================ RTASR real-time transcription ============================ */

/**
 * @brief Creates an RTASR handle.
 *
 * config_json is the engine parameter JSON (defaults match the Python constructor):
 * ```json
 * {"language":"cn","role_type":2,"pd":"","punc":null,"vad_mdn":null,
 *  "eng_lang_type":null,"chunk_size":1280,"send_interval":0.04}
 * ```
 * Notes: language is normalized to cn/en (all other values, including dialects, fall back to cn); chunk_size is the send chunk
 * size in bytes (default 1280); send_interval is the chunk send interval in seconds (default 0.04).
 *
 * @param config_json config JSON (NUL-terminated UTF-8); must not be NULL.
 * @param cb event callback; must not be NULL and must remain callable until destroy.
 * @param user user context passed through to the callback; must remain valid until destroy.
 * @param out_handle output handle; set to NULL on failure.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) for null pointer/invalid JSON/empty cb.
 */
int32_t mspeech_voice_rtasr_create(const char *config_json, MspeechVoiceCallback cb, void *user,
                                   MSpeechVoiceHandle **out_handle);

/**
 * @brief Starts the RTASR session asynchronously (parses the auth context synchronously internally, then returns immediately).
 *
 * Calling start again while running returns MSPEECH_ERR_BUSY(-28); a single session is limited to 2 hours.
 * @return 0 on success; -20 invalid handle; -31 missing auth context (an ERROR event is also reported).
 */
int32_t mspeech_voice_rtasr_start(MSpeechVoiceHandle *handle);

/**
 * @brief Copies a block of 16k/16bit mono PCM into the queue (sent in whole chunks of chunk_size).
 *
 * May also be called in the Idle state (the queue is cleared uniformly on start).
 * @param data PCM bytes; must not be NULL when len > 0.
 * @param len number of bytes.
 * @return 0 on success; -20 invalid handle; -13 negative length or data is null.
 */
int32_t mspeech_voice_rtasr_put_audio(MSpeechVoiceHandle *handle, const uint8_t *data, int32_t len);

/**
 * @brief Ends the audio stream (sends the remaining buffer and the end marker).
 * @return 0 on success; -20 invalid handle; -21 not started.
 */
int32_t mspeech_voice_rtasr_end(MSpeechVoiceHandle *handle);

/**
 * @brief Stops the session and waits for exit (15s limit; on timeout, cleanup continues in the background).
 * @return 0 on success; -20 invalid handle; -21 not started; -12 did not exit within 15s.
 */
int32_t mspeech_voice_rtasr_stop(MSpeechVoiceHandle *handle);

/**
 * @brief Releases the handle (single call; may be called from within a callback, join is deferred internally).
 * @return 0 on success; MSPEECH_ERR_INVALID_HANDLE(-20) if the handle is NULL.
 */
int32_t mspeech_voice_rtasr_destroy(MSpeechVoiceHandle *handle);

/* ============================ OST recording file transcription ============================ */

/**
 * @brief Creates an OST handle.
 *
 * config_json is the engine parameter JSON (defaults match the Python constructor):
 * ```json
 * {"business_args":{"language":"zh_cn","accent":"mandarin","domain":"pro_ost_ed",
 *                   "vspp_on":1,"speaker_num":0}}
 * ```
 *
 * @param config_json config JSON (NUL-terminated UTF-8); must not be NULL.
 * @param cb event callback; must not be NULL and must remain callable until destroy.
 * @param user user context passed through to the callback; must remain valid until destroy.
 * @param out_handle output handle; set to NULL on failure.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) for null pointer/invalid JSON/empty cb.
 */
int32_t mspeech_voice_ost_create(const char *config_json, MspeechVoiceCallback cb, void *user,
                                 MSpeechVoiceHandle **out_handle);

/**
 * @brief Transcribes a wav file asynchronously (performs auth, signing, upload and polling internally; returns immediately).
 *
 * Only PCM 16kHz/16bit/mono wav is supported; progress is reported via PROGRESS: 0 → 5 → 70 →
 * (during polling, increases per round as 70+(i+1)/n*30 up to 100) → 100,
 * on success, the cloud query response is passed through via COMPLETE; on failure, it is reported via ERROR (with "code").
 * Calling transcribe again while running returns MSPEECH_ERR_BUSY(-28); the handle can transcribe again after completion.
 * @param wav_path wav file path (NUL-terminated UTF-8); must not be NULL.
 * @return 0 on success; -20 invalid handle; -13 empty/invalid path; -31 missing auth context.
 */
int32_t mspeech_voice_ost_transcribe(MSpeechVoiceHandle *handle, const char *wav_path);

/**
 * @brief Cancel transcription (returns immediately; interrupts upload/polling, and finally reports ERROR "transcription cancelled").
 * @return 0 on success; -20 invalid handle; -21 not transcribing yet.
 */
int32_t mspeech_voice_ost_cancel(MSpeechVoiceHandle *handle);

/**
 * @brief Release the handle (single call; may be called from within a callback, joining is deferred internally).
 * @return 0 on success; MSPEECH_ERR_INVALID_HANDLE(-20) if the handle is NULL.
 */
int32_t mspeech_voice_ost_destroy(MSpeechVoiceHandle *handle);

/*
 * ============================ Event JSON schema ============================
 * (field-by-field compatible with Python cb_fn(dict); the json pointer is valid only during the callback)
 *
 * LOG(0)      {"action":"log","level":"DEBUG|INFO|WARNING|ERROR","data":"..."}
 * RESULT(1)   IAT: {"action":"result","status":0|1,"rawText":"...","sn":N,
 *                   "bg":N,"ed":N}; streaming final frames append "iat_stable":true;
 *                   status=1 indicates the session final frame (punctuation mode already applied), 0 is an intermediate result;
 *                   bg/ed are millisecond timestamps accumulated within the session.
 *             AIUI: isomorphic to IAT (no "iat_stable"): {"action":"result","status":0|1,
 *                   "rawText":"...","sn":N,"bg":N,"ed":N}; when scene=="voice",
 *                   status=1 is the final frame (full text after dynamic correction), 0 is an intermediate result; in dialect scenarios
 *                   only a single final with status=1 is reported; bg/ed are millisecond timestamps accumulated across connections.
 *             RTASR: {"action":"result","status":0|1,"rawText":"...","sn":N,
 *                   "bg":N,"ed":N,"ls":bool,"spk":"0"};
 *                   status indicates frame completeness (engine type=="0" complete frame → 1, intermediate frame → 0);
 *                   spk is the speaker identifier (taken from word-level rl, may be "0"/"1"/"2"..., carried across segments);
 *                   ls is the last-segment flag (only the last sub-segment within a segment carries a true value);
 *                   sn=seg_id, bg/ed are segment-level accumulated millisecond timestamps.
 * ERROR(2)    {"action":"error","data":"..."}; OST engine errors append "code":20304
 *             cloud-style error code (20304 = no valid audio).
 * PROGRESS(3) {"action":"progress","progress":0..100} (OST only).
 * COMPLETE(4) {"action":"complete","result":{...OST raw query response...}} (OST only).
 */

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_VOICE_H */
