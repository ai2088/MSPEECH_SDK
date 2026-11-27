/**
 * @file mspeech_capture.h
 * @brief libmspeech_capture (mspeech-capture) C ABI: system audio capture and mixing
 *        (microphone / system loopback / mix; macOS / Windows; other platforms are a stub returning -26).
 *
 * Capability interfaces:
 *   - Handle: mspeech_capture_create / start / stop / stop_ex / destroy;
 *   - PCM: 16k/mono/16bit LE, 320 samples (640 bytes) = 20ms/frame, delivered through the
 *     audio callback registered by create (the callback fires on the library's capture thread);
 *   - Events: started / stopped / error (flat JSON, delivered through the event callback; runtime
 *     error includes a fatal flag, see the event contract below);
 *   - Permissions: mspeech_capture_check_permissions.
 *
 * ABI version: mspeech_capture_abi_version() returns 2. Compared with ABI 1, ABI 2 adds
 * mspeech_capture_stop_ex and the runtime fatal error event (includes a fatal field, excludes source);
 * the existing ABI 1 symbols and semantics are unchanged (mspeech_capture_stop still returns 0 on timeout).
 *
 * Platform implementation: macOS loopback is a vendored ScreenCaptureKit (requires screen recording permission, unavailable on OS < 13);
 * Windows loopback is WASAPI loopback (AUDCLNT_STREAMFLAGS_LOOPBACK, no system permission gating —
 * check_permissions always returns granted/granted). Microphones all use cpal (on Windows, a process-level persistent
 * worker: only one capture session per process at a time, another handle's start returns -28, the same workaround as Assistant5
 * to avoid the cpal WASAPI COM apartment dangling issue).
 *
 * Return values are uniformly int32 error codes: 0 success, negative failure (see mspeech_errors.h);
 * the failure reason can be read via mspeech_capture_last_error(). The set actually used by this library:
 *   -12 timeout (stop_ex only: the worker did not exit within timeout_ms; the handle is marked detached);
 *   -13 invalid parameter (NULL handle/audio callback/output buffer, negative length, invalid config JSON,
 *       stop_ex with timeout_ms < 0);
 *   -21 invalid state (stop / stop_ex when the handle is not capturing);
 *   -25 output buffer too small (including the trailing NUL; writes no bytes);
 *   -26 platform unsupported (all capability interfaces short-circuit on non-macOS/Windows; loopback unavailable on macOS <13;
 *       Windows loopback devices with unsupported mix formats);
 *   -28 busy (the handle is already capturing; the Windows process-level session is held by another handle; the loopback session is in use);
 *   -30 system error (device/configuration/stream creation failure, loopback initialization failure, worker startup failure;
 *       after a stop join timeout, start also returns -30 and the message contains "handle unusable");
 *   -33 insufficient permission (macOS only: microphone / screen recording missing);
 *   -99 FFI boundary panic fallback.
 *
 * config_json (start parameter, may be NULL): {"source":"mic|loopback|mix"};
 *   - source defaults to mic; NULL / empty string / whitespace only → default {"source":"mic"};
 *   - invalid JSON / unknown source → -13; failure does not change the handle state (remains Idle).
 *
 * Event JSON (event callback parameter, valid only during this callback; the event callback may be NULL — events are silently dropped):
 * @verbatim
 * {"action":"capture","event":"started","source":"mic|loopback|mix"}
 * {"action":"capture","event":"stopped","source":"mic|loopback|mix"}
 * {"action":"capture","event":"error","source":"...","code":-33,"message":"..."}
 * {"action":"capture","event":"error","code":-12,"message":"...","fatal":true}
 * @endverbatim
 * started: dispatched after the worker capture chain is established and before start returns 0;
 * error (startup, includes source): a start failure (busy/detached/initialization failure) is dispatched before a non-zero return;
 * error (runtime, includes fatal, excludes source): when a running cpal stream error or WASAPI loopback
 *   pump/endpoint error occurs, the worker dispatches it **once** (first error wins), then stops the session and dispatches
 *   stopped; the -12 event for a stop_ex join timeout is dispatched synchronously on the calling thread (the handle is immediately detached,
 *   and no stopped follows). Known limitation: the macOS SCK vendor (native/macos, vendored verbatim,
 *   do not modify) provides no stream-stop notification, and when the system is muted SCK may legitimately stop delivering audio frames, so
 *   it is **impossible** to reliably distinguish at runtime between "muted" and "SCK unexpectedly stopped" — this scenario dispatches no error
 *   event and only cleans up normally on stop/destroy;
 * stopped: dispatched after the capture session completes teardown (including cleanup after a runtime fatal error).
 *
 * PCM contract (audio callback):
 *   - Format: 16000 Hz / mono / 16bit little-endian (i16 LE); 320 samples = 640 bytes per frame;
 *   - The pointer is valid only during this callback: do not store/use it after the callback returns; return quickly from the callback;
 *   - **The callback fires synchronously on the library's capture thread (worker)**, not on the calling thread; audio and event
 *     callbacks are serialized inside the library and never enter the host concurrently;
 *   - after stop / stop_ex returns successfully, no further audio/event callbacks are guaranteed (except on the join timeout path).
 *
 * Threading model and lifecycle:
 *   - The handle is not thread-safe: do not use the same handle concurrently across threads;
 *   - Callback firing thread: the four error events — start busy (-28) / detached check (-30), worker thread creation
 *     failure (-30), and stop_ex join timeout (-12) — fire synchronously on the **calling thread**;
 *     all other started/stopped/runtime error events fire on the library's worker thread;
 *   - audio and event callbacks are serialized inside the library and **never execute concurrently** (the host need not treat them as reentrant);
 *   - calling mspeech_capture_stop / stop_ex / start / destroy from within a callback is **forbidden**
 *     (the worker waits for its own exit / event dispatch and callback serialization mutexes deadlock against each other / freeing state the calling thread is still
 *     using); call from a host thread when stopping is needed;
 *   - stop / stop_ex are only valid for Running → Idle; when Idle → -21;
 *   - mspeech_capture_stop: waits for the worker to exit (default limit 8s); on join timeout it still returns 0
 *     (legacy ABI 1 semantics, no timeout event dispatched);
 *   - mspeech_capture_stop_ex: the wait limit is specified by timeout_ms (0 = default 8s; >0 =
 *     specified milliseconds; <0 → -13); a join timeout returns -12 and dispatches once on the calling thread
 *     {"action":"capture","event":"error","code":-12,"message":"stop join timeout; handle detached","fatal":true};
 *   - a join timeout in either stop is an exceptional path: the handle is marked detached — subsequent start calls are rejected
 *     (-30, message contains "handle unusable"); destroy can still be called safely, but callbacks are no longer guaranteed to have
 *     stopped (the host must ensure user data remains valid during this period);
 *   - destroy single-use semantics: stops internally first, then releases; after destruction the handle is immediately invalid, and using it again is
 *     undefined behavior; destroy(NULL) → -13.
 *
 * Permission notes (System Settings → Privacy & Security; check_permissions outputs three values):
 * @verbatim
 * {"microphone":"granted|denied|unknown","screen_capture":"granted|denied|unknown"}
 * @endverbatim
 *   - Microphone: required by the mic and mix sources; start → -33 when unauthorized;
 *   - Screen recording: required by the loopback and mix sources; start → -33 when unauthorized;
 *   - unknown (undetermined/cannot be queried) is treated as unauthorized (also -33, to help guide the user through granting permission).
 *
 * System requirements:
 *   - macOS: loopback (loopback / mix) requires macOS 13+ (ScreenCaptureKit) and screen recording permission:
 *     on lower versions **with screen recording permission granted**, start → -26 (if unauthorized, -33 still takes precedence); mix's loopback
 *     being unavailable does **not degrade** to microphone-only; returns the actual cause: -33 permission / -26 version / -28 in use /
 *     -30 initialization failure (decision #12); the microphone requires microphone permission; no input device / stream creation failure → -30;
 *   - Windows: WASAPI loopback has no version/permission gating (check_permissions is always granted);
 *     the engine resamples from the endpoint's actual mix sample rate (e.g. 44.1 kHz / 48 kHz) to 16 kHz; no render endpoint /
 *     stream creation failure → -30; the microphone likewise has no system permission gating.
 */

#ifndef MSPEECH_CAPTURE_H
#define MSPEECH_CAPTURE_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief PCM audio callback (registered by create).
 * @param data First address of the i16 LE sample data; each frame is exactly 320 samples = 640 bytes;
 *             the pointer is valid only during this callback.
 * @param len Byte count for this callback (always 640).
 * @param user user_data passed in at creation (may be NULL).
 */
typedef void (*MspeechCaptureAudioCallback)(const uint8_t *data, int32_t len, void *user);

/**
 * @brief Capture event callback (registered by create).
 * @param event_json Event payload (UTF-8 JSON + NUL): {"action":"capture",...};
 *                   the pointer is valid only during this callback; the callback is generally fired by the library's capture worker thread
 *                   (exception: the four error events — start busy -28 / detached check -30 / worker thread creation
 *                   failure -30 / stop_ex join timeout -12 — fire synchronously on the calling thread),
 *                   and should return quickly. audio and event callbacks never execute concurrently.
 * @param user user_data passed in at creation (may be NULL).
 */
typedef void (*MspeechCaptureEventCallback)(const char *event_json, void *user);

/**
 * @brief Return the ABI version number.
 * @return Always returns 2 (ABI 2: adds mspeech_capture_stop_ex and the runtime fatal error event).
 */
int32_t mspeech_capture_abi_version(void);

/**
 * @brief Read the most recent error text (UTF-8, NUL-terminated).
 * @param buf Output buffer; must not be NULL when len > 0.
 * @param len Buffer size in bytes.
 * @return Number of bytes written (excluding the trailing NUL); returns MSPEECH_ERR_INVALID_PARAMETER(-13) on invalid parameters.
 */
int32_t mspeech_capture_last_error(char *buf, int32_t len);

/**
 * @brief Register the audio/event callbacks and create a capture handle (purely in-memory operation, does not start capture).
 *
 * @param cb PCM audio callback; must not be NULL (NULL → -13), and must remain valid until destroy;
 *           see "PCM contract" at the top of the file for the callback contract (fires on the library's capture thread).
 * @param event_cb Event callback; may be NULL (events are silently dropped); if non-NULL, must remain valid until destroy.
 * @param user user_data passed through to both callbacks; may be NULL.
 * @param out_handle Output handle; must not be NULL (NULL → -13); set to NULL on failure.
 * @return 0 on success; -13 if cb / out_handle is NULL; -26 if the platform is unsupported.
 */
int32_t mspeech_capture_create(MspeechCaptureAudioCallback cb, MspeechCaptureEventCallback event_cb,
                               void *user, void **out_handle);

/**
 * @brief Start capture; config_json selects the capture source (NULL / empty string / whitespace only → default mic).
 *
 * Value: {"source":"mic|loopback|mix"} (source defaults to mic); invalid JSON / unknown source
 * → -13 (state remains Idle). Engine error codes pass through directly: -33 permission (missing mic / missing screen recording),
 * -26 loopback unavailable (macOS <13), -28 busy (already capturing / loopback session in use), -30 system error. * the `mix` loopback being unavailable does **not degrade** to microphone-only (decision #12).
 *
 * Events (see the top of the file): started is already dispatched before 0 is returned; except for the -13 parameter error, the failure path has already dispatched
 * error before returning non-zero.
 *
 * @param handle Handle created by mspeech_capture_create and not yet destroyed; must not be NULL.
 * @param config_json NUL-terminated JSON string (may be NULL, equivalent to the default mic).
 * @return 0 on success; -13 if handle is NULL / config is invalid; -26 platform unsupported / loopback version too low;
 *         -28 busy; -30 system error (including start on a detached handle); -33 insufficient permission.
 */
int32_t mspeech_capture_start(void *handle, const char *config_json);

/**
 * @brief Stop capture (blocks until the library's capture thread exits; for join timeout see "Threading model" at the top of the file).
 *
 * After a normal return, no further callbacks are guaranteed; stop when Idle → -21.
 * A join timeout keeps the legacy ABI 1 semantics: **still returns 0**, dispatches no timeout error event, but the handle has been
 * marked detached (subsequent start → -30, destroy remains safe). Callers who need the timeout error code and fatal event
 * should use mspeech_capture_stop_ex.
 * **Calling it from within a callback is forbidden** (the worker would wait for its own exit, blocking until the timeout and leaving the handle detached).
 *
 * @param handle Handle created by mspeech_capture_create and not yet destroyed; must not be NULL.
 * @return 0 on success (including join timeout); -13 if handle is NULL; -21 if not capturing; -26 platform unsupported.
 */
int32_t mspeech_capture_stop(void *handle);

/**
 * @brief Stop capture (with join timeout; ABI 2).
 *
 * After a normal return, no further callbacks are guaranteed; when Idle → -21.
 * A join timeout returns -12: the handle is marked detached (subsequent start → -30, destroy remains safe),
 * and a fatal error event is dispatched synchronously once on the **calling thread**:
 * @verbatim
 * {"action":"capture","event":"error","code":-12,"message":"stop join timeout; handle detached","fatal":true}
 * @endverbatim
 * After a timeout, callbacks are no longer guaranteed to have stopped (the host must ensure user data remains valid during this period).
 * **Calling it from within a callback is forbidden** (the worker would wait for its own exit).
 *
 * @param handle Handle created by mspeech_capture_create and not yet destroyed; must not be NULL.
 * @param timeout_ms Wait limit (milliseconds): 0 = default limit (8s); >0 = specified milliseconds;
 *        <0 = invalid parameter (-13).
 * @return 0 on success; -12 join timeout (fatal error event already dispatched); -13 if handle is NULL /
 *         timeout_ms < 0; -21 if not capturing; -26 platform unsupported.
 */
int32_t mspeech_capture_stop_ex(void *handle, int32_t timeout_ms);

/**
 * @brief Destroy the handle (single-use semantics: the handle is immediately invalid after destruction; further use is undefined behavior).
 *
 * If running, capture is stopped first automatically; a detached handle (stop join timeout) can still be released safely, but afterwards
 * callbacks may continue (the host must ensure user data remains valid).
 * **Calling it from within a callback is forbidden** (it frees state the calling thread is still using).
 *
 * @param handle Handle created by mspeech_capture_create and not yet destroyed; must not be NULL.
 * @return 0 on success; -13 if handle is NULL; -26 platform unsupported.
 */
int32_t mspeech_capture_destroy(void *handle);

/**
 * @brief Query permission status (callable from any thread).
 *
 * Output JSON (written on success, NUL-terminated):
 * @verbatim
 * {"microphone":"granted|denied|unknown","screen_capture":"granted|denied|unknown"}
 * @endverbatim
 * unknown is treated as unauthorized in start (-33, see "Permission notes" at the top of the file).
 *
 * @param out_json Output buffer; must not be NULL; NUL-terminated on success.
 * @param out_len Buffer size in bytes; out_len == 0 is treated as buffer too small (-25); a negative value is treated as an invalid parameter (-13).
 * @return 0 on success; -13 if out_json is NULL / out_len < 0;
 *         MSPEECH_ERR_BUFFER_TOO_SMALL(-25) if the buffer cannot hold "JSON + trailing NUL" (zero writes);
 *         -26 platform unsupported.
 */
int32_t mspeech_capture_check_permissions(char *out_json, int32_t out_len);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_CAPTURE_H */
