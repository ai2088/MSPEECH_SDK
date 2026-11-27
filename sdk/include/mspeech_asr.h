/**
 * @file mspeech_asr.h
 * @brief libmspeech_asr (mspeech-asr) C ABI: offline speech recognition (SenseVoice + Silero VAD).
 *
 * ABI version: mspeech_asr_abi_version() returns 1.
 *
 * Capability interface (9 symbols):
 *   - Skeleton: mspeech_asr_abi_version / last_error;
 *   - context: create / destroy / preload;
 *   - session: start / push / finish / session_destroy.
 *
 * Model:
 *   - request may pass `model_bundle` (legacy payload compatible) or flat fields;
 *   - model_dir is required; model_path/tokens_path/vad_model_path are optional and default
 *     `<model_dir>/model_q8.onnx`, `<model_dir>/tokens.txt`,
 *     `<model_dir>/silero-vad/model.onnx`;
 *   - provider defaults to `cpu`; num_threads defaults to available parallelism clamped to 1..4.
 *
 * request_json (preload/start):
 * @verbatim
 * {"model_bundle":{"model_dir":"…","model_path":"…","tokens_path":"…","vad_model_path":"…","provider":"cpu"},
 *  "language":"auto","language_preference":"en","accent":"",
 *  "num_threads":0,"session_id":"offline-1",
 *  "sample_rate":16000,"channels":1,"sample_format":"s16le"}
 * @endverbatim
 * Optional config_json for create: `{"ascii_model_root":"C:\\Users\\Public\\Assistant5\\offline_models"}`.
 *
 * Output: push/finish writes `{"texts":["…"]}` (UTF-8 + NUL). Insufficient buffer returns -25,
 * in which case the result is kept in the session; retrying the same call with a larger buffer returns that result and
 * **does not consume the PCM again**. Do not keep pushing new audio while a pending result has not been retrieved.
 *
 * Error codes: 0 success; -13 invalid argument/JSON/model field; -16 load/ABI; -20 invalid handle;
 * -21 invalid state (not started/already finished); -25 insufficient output buffer; -28 busy (an active
 * session exists / session not destroyed on destroy); -30 engine/VAD/model load failure; -99 FFI panic.
 *
 * Threading model: context/session are not thread-safe; the host must call them serially; session_destroy
 * is single-shot semantics; the pointer is invalid after destruction. All extern functions isolate panics with catch_unwind.
 */

#ifndef MSPEECH_ASR_H
#define MSPEECH_ASR_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/** @brief Returns the ABI version (fixed at 1). */
int32_t mspeech_asr_abi_version(void);

/** @brief Reads the most recent error text (UTF-8 + NUL); writes an empty string when there is no error. */
int32_t mspeech_asr_last_error(char *out, int32_t out_len);

/**
 * @brief Creates a recognition context (caches the recognizer).
 * @param config_json may be NULL/empty/`{}`; ascii_model_root is optional.
 * @param out_ctx set to NULL on failure.
 */
int32_t mspeech_asr_create(const char *config_json, void **out_ctx);

/** @brief Destroys the context; returns -28 when an active session exists. */
int32_t mspeech_asr_destroy(void *ctx);

/** @brief Preloads the model; request_json is the same as for start. */
int32_t mspeech_asr_preload(void *ctx, const char *request_json);

/**
 * @brief Starts a session.
 * @param out_session set to NULL on failure; returns -28 when an active session already exists.
 */
int32_t mspeech_asr_start(void *ctx, const char *request_json, void **out_session);

/**
 * @brief Inputs raw s16le PCM (16k/mono) and outputs JSON `{"texts":[...]}`.
 * @param pcm NULL/len<=0/odd length → -13.
 */
int32_t mspeech_asr_push(void *session, const uint8_t *pcm, int32_t len,
                         char *out_json, int32_t out_len);

/** @brief Flushes the VAD and outputs the remaining text; repeated finish returns -21. */
int32_t mspeech_asr_finish(void *session, char *out_json, int32_t out_len);

/** @brief Destroys the session (may be called after finish); the pointer is invalid after the call. */
int32_t mspeech_asr_session_destroy(void *session);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_ASR_H */
