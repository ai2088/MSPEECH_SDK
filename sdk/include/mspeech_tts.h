/**
 * @file mspeech_tts.h
 * @brief libmspeech_tts (mspeech-tts) C ABI 2: cloud speech synthesis (speaker / synthesis / playback /
 *        PCM streaming / output device selection).
 *
 * ABI 2 is an **incremental** upgrade:
 *   - mspeech_tts_abi_version() returns 2;
 *   - the 12 exported signatures, return codes, and event kind 0..4 semantics of ABI1 are unchanged;
 *   - 9 new exports (device enumeration/selection, playback state, PCM streaming and per-stream control, global stop);
 *   - new event kind 5 = MSPEECH_TTS_EVENT_DEVICE;
 *   - event JSON may add new fields (ABI1 parsers must ignore unknown fields).
 * mspeech_cloud_abi_version() stays at 1 (the domain wrapper ABI is unchanged); the TTS member version is authoritative.
 *
 * Capabilities:
 *   - Speaker configuration: mspeech_tts_get_speakers_json synchronously returns the cloud configuration (6h cache +
 *     built-in 20-speaker fallback; still returns 0 on network failure);
 *   - Synthesis only: mspeech_tts_start synthesizes text, PCM (16k/16bit/mono) is delivered back via the audio callback,
 *     without playback;
 *   - Synthesize and play: mspeech_tts_play / mspeech_tts_audition synthesize, then output through the in-library global player
 *     (default or explicitly selected device, automatic preemption);
 *   - Raw PCM streaming: mspeech_tts_pcm_stream_open allocates a handle-level stream_id,
 *     mspeech_tts_pcm_stream_write non-blockingly pushes interleaved s16le, supports zero-length is_last,
 *     per-stream pause/resume/stop;
 *   - Output device: stable ID enumeration, process-level selection, create/stream-level override.
 * All authentication context (app_id / serial_no / proxy) is resolved automatically inside the library via mspeech-spark,
 * callers do not need to pass it in.
 *
 * Return values are uniformly int32 error codes: 0 success, negative failure (see mspeech_errors.h);
 * the failure reason can be read via mspeech_tts_last_error(). Common codes:
 *   -12 stop wait timeout (converges in the background);
 *   -13 invalid argument (NULL / invalid JSON / ID syntax / odd or half-frame length / is_last not 0/1);
 *   -20 invalid handle; -21 no active stream/session (stale/unauthorized write, repeated stop, etc.);
 *   -25 caller buffer too small (including trailing NUL);
 *   -26 unsupported (platform capability missing); -28 busy (synthesis running on the same handle);
 *   -31 missing authentication context; -32 audio device open/write/loss/enumeration failure;
 *   -99 FFI boundary panic fallback.
 *
 * ============================ Threads / Lifecycle ============================
 * - After create, the handle internally owns a core thread (tokio runtime) and a dispatch thread; all interfaces may be called from any thread.
 * - Event/audio callbacks are all triggered on the dispatch thread (single dispatch thread, ordered by the same queue); callback argument pointers
 *   (json / data) are valid only during this callback and must be parsed or copied immediately.
 * - Playback control calls on the same handle are serialized by the caller (the library does not add locking to serialize them).
 * - The following interfaces may be called from within event/audio callbacks (non-blocking): pause_playback, resume_playback,
 *   pause_stream, resume_stream, stop_stream, stop_playback, pcm_stream_write
 *   (large-block streaming is recommended on a worker thread), destroy (joins internally with a delay; no more callbacks for that handle after it returns).
 * - The following interfaces block and **must not be called from callbacks**: start, play, audition, stop (up to 15s),
 *   get_speakers_json, get_output_devices_json, pcm_stream_open (up to about 2s device
 *   open timeout).
 * - There is only one global playback session: play / audition / pcm_stream_open preempt the current playback
 *   (the old stream receives playback_state=stopped, then the new stream started). Cross-handle preemption is allowed; late
 *   writes/controls on the old handle return -21.
 * - stop(handle) stops both the text synthesis of that handle and the active PCM stream of that handle; returns -21 after being preempted.
 * - destroy(handle) silently stops that handle's active playback (including PCM streams); no more callbacks after it returns.
 * - Device selection state and the player are library-level singletons; **do not load mspeech_cloud and
 *   mspeech_tts in the same process at the same time** (each has its own GlobalPlayer/device state). The host should load only the domain library.
 *
 * Typical flows:
 *   Speakers: get_speakers_json -> (display speakers) -> play(speaker_index) / audition
 *   Synthesis only: create -> start -> (receive segment_progress / audio callback / complete) -> stop -> destroy
 *   Text playback: create({"output_device_id"}) -> play -> (receive playback_state / device)
 *             -> pause/resume_playback -> stop -> destroy
 *   PCM streaming: create -> pcm_stream_open -> pcm_stream_write* -> (is_last=1)
 *             -> (receive playback_state=completed) -> stop_stream / destroy
 *   Device: get_output_devices_json -> set_output_device -> (takes effect on the next play/open)
 *
 * ============================ Output Device ID Syntax ============================
 * - "default": follow the system default output; when the OS default route changes, cpal can automatically re-route and report
 *   device(changed);
 * - "<host>:<backend-id>": cpal 0.18 stable DeviceId (e.g. coreaudio:<CoreAudio UID>,
 *   wasapi:<endpoint-id>); opaque to the caller, case-sensitive, ≤512 bytes;
 * - Fallback syntax (produced by the platform implementation only when the native ID is unavailable):
 *   "name:<percent-encoded-name>#<ordinal>".
 *
 * Device selection priority (high → low):
 *   1. pcm_stream_open.config_json.output_device_id
 *   2. create.config_json.output_device_id
 *   3. mspeech_tts_set_output_device(...) process-level selection
 *   4. System default ("default")
 * set_output_device does not affect active streams, nor does it override handle-level explicit settings; device resolution occurs each time
 * play/audition/pcm_stream_open opens (hot-plug supported); at creation/setting only the syntax is validated.
 */

#ifndef MSPEECH_TTS_H
#define MSPEECH_TTS_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Opaque TTS handle (created by mspeech_tts_create).
 */
typedef struct MSpeechTtsHandle MSpeechTtsHandle;

/**
 * @brief Event callback (see mspeech_tts_event_kind for kind).
 * @param kind Event type.
 * @param json Event payload (UTF-8 JSON + NUL), valid only during this callback; always JSON
 *              text (falls back to "{}" when there is no payload), never NULL.
 * @param user user_data passed at creation time.
 */
typedef void (*MspeechTtsEventCallback)(int32_t kind, const char *json, void *user);

/**
 * @brief Audio callback (triggered only in start synthesis mode; play/audition/PCM streaming do not deliver it).
 * @param data PCM L16 / 16kHz / 16bit / mono; valid only during this callback, never NULL.
 * @param len Byte count (follows server frames, variable length).
 * @param user user_data passed at creation time.
 */
typedef void (*MspeechTtsAudioCallback)(const uint8_t *data, int32_t len, void *user);

/**
 * @brief Event kind (first parameter of the event callback; discriminator values are frozen and must not be changed).
 */
typedef enum mspeech_tts_event_kind {
    /** Logging: {"action":"log","level":"DEBUG|INFO|WARNING|ERROR","data":"..."} */
    MSPEECH_TTS_EVENT_LOG = 0,
    /** Error: {"action":"error","data":"...","code":N,
     *         "stream_id":N,"source":"text|pcm","device_id":"...","fatal":bool}
     *  (ABI1 clients only need to read action/data/code; the additional fields are new in ABI2. fatal=true
     *   indicates playback termination: device open/write/loss, playback entry authentication failure, aggregate of all segment failures;
     *   fatal=false is a recoverable segment error.) */
    MSPEECH_TTS_EVENT_ERROR = 1,
    /** Playback state: {"action":"playback_state","state":...,"played_ms":N,"total_ms":N,
     *             "stream_id":N,"source":"text|pcm","device_id":"..."}
     *  state values started/paused/resumed/completed/stopped */
    MSPEECH_TTS_EVENT_PLAYBACK_STATE = 2,
    /** Segment progress: {"action":"segment_progress","segment":i,"total":n} */
    MSPEECH_TTS_EVENT_SEGMENT_PROGRESS = 3,
    /** Synthesis complete: {"action":"complete","segments":n,"audio_ms":N} (start only) */
    MSPEECH_TTS_EVENT_COMPLETE = 4,
    /** Output device (new in ABI2):
     *  {"action":"device","event":"lost|changed","id":"...","name":"...",
     *   "is_default":bool,"reason":"not_available|stream_invalidated|route_changed"}
     *  lost: device lost; changed: default route changed (the stream continues, only the event device_id is updated). */
    MSPEECH_TTS_EVENT_DEVICE = 5
} mspeech_tts_event_kind;

/**
 * @brief Returns the TTS ABI version number.
 * @return Always returns 2. The host should check this value before resolving new ABI2 symbols; an ABI1 library should give a clear
 *         "ABI mismatch" error instead of a missing symbol error.
 */
int32_t mspeech_tts_abi_version(void);

/**
 * @brief Set the host client version (dual-track with the SDK version).
 * @param version NUL-terminated UTF-8; NULL or blank clears the override and falls back to the SDK version.
 * @return 0 on success; MSPEECH_ERR_INVALID_PARAMETER(-13) if invalid (>128 bytes/control characters).
 */
int32_t mspeech_tts_set_app_version(const char *version);

/**
 * @brief Read the most recent error text (UTF-8, NUL-terminated).
 * @param buf Output buffer; must not be NULL when len > 0.
 * @param len Buffer size in bytes.
 * @return Number of bytes written (excluding the terminating NUL); returns MSPEECH_ERR_INVALID_PARAMETER(-13) on invalid parameters.
 */
int32_t mspeech_tts_last_error(char *buf, int32_t len);

/**
 * @brief Synchronously fetch the speaker configuration JSON. Blocks until fetch/cache/fallback completes (on network failure, falls back to the built-in
 *        20 speakers, which is not an error).
 *
 * request_json may be NULL/empty string (default request): {"locale"?: "zh_cn|en|...",
 * "channel"?: "..."}. Output JSON shape:
 * `{"version":N,"is_local_fallback":bool,"total_count":N,"speakers":[{"index":N,
 * "vcn":"...","display_name":"...","gender":"...","display_language":"...",
 * "audition_text":"...","avatar_url":"..."}]}`; `audition_text` is already selected per the requested locale.
 *
 * @param request_json Request JSON (NUL-terminated UTF-8); may be NULL.
 * @param out_json Output buffer (NUL-terminated JSON).
 * @param out_len Buffer size in bytes; must be > 0.
 * @return 0 on success; -13 invalid request_json / empty buffer / out_len <= 0;
 *         MSPEECH_ERR_BUFFER_TOO_SMALL(-25) buffer too small (including the terminating NUL; no bytes are written).
 */
int32_t mspeech_tts_get_speakers_json(const char *request_json, char *out_json, int32_t out_len);

/**
 * @brief Create a TTS handle.
 *
 * config_json is the JSON of session parameter defaults (may be NULL → defaults):
 * `{"speed":50,"volume":50,"pitch":50,
 *   "output_device_id":"coreaudio:BuiltInSpeakerDevice"}`
 *   - speed/volume/pitch 0..100, default 50;
 *   - output_device_id optional (alias output_device): absent/null → falls back to the process-level selection;
 *     "default" → forces the system default; anything else is a stable device ID. On creation only syntax is validated (≤512 bytes,
 *     no control characters); the device is not required to exist.
 *
 * @param config_json Configuration JSON (NUL-terminated UTF-8); may be NULL.
 * @param event_cb Event callback; must not be NULL and must remain callable until destroy.
 * @param audio_cb Audio callback; only required for start synthesis mode, may be NULL (when NULL, start
 *                 PCM is silently discarded without error).
 * @param user User context passed through to the callbacks; must remain valid until destroy.
 * @param out_handle Output handle; set to NULL on failure.
 * @return 0 on success; -13 null pointer/invalid JSON/event_cb is NULL/invalid output_device_id syntax.
 */
int32_t mspeech_tts_create(const char *config_json, MspeechTtsEventCallback event_cb,
                           MspeechTtsAudioCallback audio_cb, void *user,
                           MSpeechTtsHandle **out_handle);

/**
 * @brief Synthesis only: request `{"text":"...","speaker_index":0 or "vcn":"...",
 *        "speed"?:50,"volume"?:50,"pitch"?:50}`; PCM is delivered via the audio callback, not played.
 *
 * text is required; speaker_index is resolved to vcn first via the current speaker list (zh_cn projection); vcn may be
 * passed directly; overly long text is automatically split into segments and synthesized serially. Results are reported via segment_progress / complete events.
 * This mode does not emit playback_state.
 *
 * @param handle Handle returned by create.
 * @param request_json Request JSON (NUL-terminated UTF-8); must not be NULL.
 * @return 0 on success; -20 invalid handle; -13 null pointer/invalid JSON/missing text/missing speaker or
 *         speaker_index cannot be resolved; -31 missing authentication context (an ERROR event is also reported);
 *         MSPEECH_ERR_BUSY(-28) a session is already running on the same handle.
 */
int32_t mspeech_tts_start(MSpeechTtsHandle *handle, const char *request_json);

/**
 * @brief Synthesize and play: request shape is the same as start; audio is output to the selected device via the library's global player
 *        (create's output_device_id → process-level selection → system default), automatically preempting the current
 *        playback (the old session receives playback_state=stopped, then the new session receives started).
 *
 * Events during playback:
 *   - playback_state started/paused/resumed/completed/stopped (with stream_id /
 *     source="text" / device_id);
 *   - natural completion (confirmed by the device drain probe) emits only completed; stop/preemption emits only stopped;
 *   - all segments fail: emit error(fatal=true) once, then stopped, and no completed;
 *   - device open failure: device(lost) (only on explicit device loss) + error(-32,fatal=true) +
 *     stopped; this function returns -32.
 *
 * @param handle Handle returned by create.
 * @param request_json Request JSON (NUL-terminated UTF-8); must not be NULL.
 * @return 0 on success; -20 invalid handle; -13 invalid parameter/request; -31 missing authentication context;
 *         -32 failed to open the playback device; -28 a session is already running on the same handle.
 */
int32_t mspeech_tts_play(MSpeechTtsHandle *handle, const char *request_json);

/**
 * @brief Audition a speaker: equivalent to play (auto-preempts); text and voice are taken from the speaker list.
 *
 * @param handle Handle returned by create.
 * @param speaker_index Speaker index (from the index output by get_speakers_json).
 * @param text Custom audition text (NUL-terminated UTF-8); when NULL, uses the speaker's
 *             audition_text; an empty string is treated as invalid.
 * @return Same as play; -13 if speaker_index cannot be resolved / the speaker has no audition text / the custom text is empty.
 */
int32_t mspeech_tts_audition(MSpeechTtsHandle *handle, int32_t speaker_index, const char *text);

/**
 * @brief Pause global playback (player singleton; synthesis continues and the buffer keeps accumulating).
 *
 * No-op and idempotent when no playback is in progress. May be called from event/audio callbacks. The current implementation always succeeds (pause only
 * toggles in-memory state and does no device IO); MSPEECH_ERR_AUDIO_PLAYBACK(-32) is reserved for
 * the device error path.
 * @return 0 on success (including when nothing is playing).
 */
int32_t mspeech_tts_pause_playback(void);

/**
 * @brief Resume global playback (continues from the pause point).
 *
 * No-op and idempotent when no playback is in progress. May be called from event/audio callbacks. The current implementation always succeeds (resume only
 * toggles in-memory state and does no device IO); MSPEECH_ERR_AUDIO_PLAYBACK(-32) is reserved for
 * the device error path.
 * @return 0 on success (including when nothing is playing).
 */
int32_t mspeech_tts_resume_playback(void);

/**
 * @brief Stop this handle: if synthesis is running, cancel it and wait for convergence (up to 15s); the handle's active playback
 *        (text or PCM, including the drain/pause window after synthesis ends) stops immediately and clears the unplayed buffer
 *        (without mistakenly stopping another session after preemption); returns -21 when neither synthesis nor playback is active.
 *
 * Stopping emits only playback_state=stopped and produces no complete/completed.
 * After the handle returns to Idle, start/play/audition/pcm_stream_open can be called again.
 * Blocks (up to 15s); **must not be called from within a callback**.
 *
 * @param handle Handle returned by create.
 * @return 0 on success; -20 invalid handle; -21 neither synthesis nor playback is active;
 *         MSPEECH_ERR_TIMEOUT(-12) did not exit within 15s (it will still converge in the background).
 */
int32_t mspeech_tts_stop(MSpeechTtsHandle *handle);

/**
 * @brief Release the handle (single call; may be called from within a callback, internally defers the join).
 * destroy silently stops the handle's active playback (including PCM streams); after it returns, no further callbacks are triggered for this handle.
 * @param handle Handle returned by create.
 * @return 0 on success; MSPEECH_ERR_INVALID_HANDLE(-20) if the handle is NULL.
 */
int32_t mspeech_tts_destroy(MSpeechTtsHandle *handle);

/* ============================ New exports in ABI 2 ============================ */

/**
 * @brief Enumerate output devices and write JSON (NUL-terminated).
 *
 * request_json may be NULL/empty string/`{}`; unknown fields are ignored; invalid JSON / non-object → -13.
 * Output shape:
 * {
 *   "version": 1,
 *   "host": "coreaudio|wasapi|alsa",
 *   "default_id": "<stable ID>|null",
 *   "selected_id": "default|<stable ID>",
 *   "devices": [
 *     {"id":"default","name":"","is_available":true,
 *      "channels":2|null,"sample_rate":48000|null,"host":"..."},
 *     {"id":"coreaudio:...","name":"MacBook Pro Speakers","is_default":true,
 *      "is_available":true,"channels":2,"sample_rate":48000,"host":"..."}
 *   ]
 * }
 * The synthetic "default" entry is always first (empty name, localized by the host); physical devices are sorted by
 * (host,name,id). Device names are raw OS names (not localized).
 * Blocking call (may enumerate/query devices), **must not be called from a callback**.
 *
 * @param request_json Request JSON (NUL-terminated UTF-8); may be NULL.
 * @param out_json Output buffer (NUL-terminated JSON).
 * @param out_len Buffer size in bytes; must be > 0.
 * @return 0 on success; -13 empty buffer/out_len<=0/invalid request_json;
 *         -25 buffer too small (including trailing NUL, no bytes written); -32 host/enumeration failure.
 */
int32_t mspeech_tts_get_output_devices_json(const char *request_json,
                                            char *out_json, int32_t out_len);

/**
 * @brief Set the process-level default output device selection.
 *
 * device_id NULL/empty string/"default" → clear (fall back to the system default); otherwise a stable device ID.
 * Syntax validation only (≤512 bytes, no control characters); the device need not exist; does not affect active streams.
 * Returns quickly; may be called from any thread.
 *
 * @param device_id Device ID (NUL-terminated UTF-8); may be NULL.
 * @return 0 on success; -13 semantically invalid (too long/control characters).
 */
int32_t mspeech_tts_set_output_device(const char *device_id);

/**
 * @brief Synchronous playback state snapshot JSON (NUL-terminated).
 *
 * No active session: `{"active":false}`;
 * Active session:
 * `{"active":true,"stream_id":N,"source":"text|pcm","state":"playing|paused",
 *   "device_id":"...","played_ms":N,"total_ms":N}`.
 * played_ms/total_ms basis: source frames × 1000 / input sample rate (floor); when completed,
 * played_ms == total_ms (within rounding).
 * Fast call; may be called from any thread.
 *
 * @param out_json Output buffer (NUL-terminated JSON).
 * @param out_len Buffer size in bytes; must be > 0.
 * @return 0 on success; -13 empty buffer/out_len<=0; -25 buffer too small (including trailing NUL).
 */
int32_t mspeech_tts_get_playback_state_json(char *out_json, int32_t out_len);

/**
 * @brief Open a handle-level PCM push stream: allocate stream_id, preempt current playback, resolve device and start the stream.
 *
 * config_json (NULL → all defaults):
 * `{"sample_rate":16000,"channels":1,"sample_format":"s16le",
 *   "output_device_id":"default"}`
 *   - sample_rate defaults to 16000, valid 8000..=192000;
 *   - channels defaults to 1, valid 1 or 2; stereo is downmixed to mono as (L+R)/2 then resampled;
 *   - sample_format defaults to "s16le", ABI2 only supports s16le;
 *   - output_device_id optional (alias output_device), stream-level override (highest priority).
 * Synthesis running on the same handle → -28 (cross-handle preemption is allowed). Device open failure → -32 and
 * *out_stream_id = 0, with concurrent device(lost) (explicit device loss only) + error(-32,fatal=true)
 * + stopped events.
 * May block until the device open timeout (2s), **must not be called from a callback**.
 *
 * @param handle Handle returned by create.
 * @param config_json Configuration JSON (NUL-terminated UTF-8); may be NULL.
 * @param out_stream_id Output stream ID (0 on failure, non-zero on success).
 * @return 0 on success; -20 invalid handle; -13 invalid argument/configuration;
 *         -28 synthesis running on the same handle; -32 device open failure.
 */
int32_t mspeech_tts_pcm_stream_open(MSpeechTtsHandle *handle,
                                    const char *config_json,
                                    uint64_t *out_stream_id);

/**
 * @brief Non-blocking push of one chunk of interleaved s16le PCM.
 *
 * - data/len is one PCM chunk; len must be an integer number of frames (`len % (2*channels) == 0`) and ≤4 MiB;
 * - is_last=1 marks end of source (zero length is valid, fixing the issue where an empty trailing chunk could not complete); writing after
 *   end of source → -21;
 * - not the current active stream of this handle (stale/unauthorized write) → -21;
 * - zero length + is_last=0 is a valid no-op;
 * - may be called from any thread (large chunks are recommended on a business thread); non-blocking (short lock + buffer enqueue).
 *
 * @param handle Handle returned by create.
 * @param stream_id Stream ID returned by pcm_stream_open.
 * @param data PCM data; must not be NULL when len>0.
 * @param len Byte count.
 * @param is_last 0=continue, 1=end of source.
 * @return 0 on success; -20 invalid handle; -13 NULL data (len>0)/len<0/len>4 MiB/
 *         odd or half frame/is_last not 0/1/stream_id=0; -21 stream not active/not this handle/ended.
 */
int32_t mspeech_tts_pcm_stream_write(MSpeechTtsHandle *handle,
                                     uint64_t stream_id,
                                     const uint8_t *data,
                                     int32_t len,
                                     int32_t is_last);

/**
 * @brief Pause the active PCM stream of this handle (writes keep accumulating in the buffer); idempotent.
 *
 * Non-blocking; may be called from a callback. stream_id=0 → -13; not this handle's active stream/ended → -21.
 * @return 0 on success; -20 invalid handle; -13 stream_id=0; -21 not active/not this handle.
 */
int32_t mspeech_tts_pause_stream(MSpeechTtsHandle *handle, uint64_t stream_id);

/**
 * @brief Resume the active PCM stream of this handle; idempotent.
 *
 * Non-blocking; may be called from a callback. Return codes are the same as mspeech_tts_pause_stream.
 */
int32_t mspeech_tts_resume_stream(MSpeechTtsHandle *handle, uint64_t stream_id);

/**
 * @brief Stop the active PCM stream of this handle: clear the buffer, flush the device queue, emit stopped.
 *
 * Non-blocking; may be called from a callback. stream_id=0 → -13; not this handle's active stream/ended → -21.
 * @return 0 on success; -20 invalid handle; -13 stream_id=0; -21 not active/not this handle.
 */
int32_t mspeech_tts_stop_stream(MSpeechTtsHandle *handle, uint64_t stream_id);

/**
 * @brief Globally stop the current playback session (text or PCM, regardless of owner); stops playback only, does not cancel synthesis.
 *
 * Active session → 0 (emits stopped); none → -21. Non-blocking; may be called from a callback.
 * @return 0 on success; -21 no active playback.
 */
int32_t mspeech_tts_stop_playback(void);

/*
 * ============================ Event JSON schema ============================
 * (the json pointer is valid only during the callback; aligned with the voice event shape)
 *
 * LOG(0)              {"action":"log","level":"DEBUG|INFO|WARNING|ERROR","data":"..."}
 * ERROR(1)            {"action":"error","data":"...","code":N,
 *                      "stream_id":N,"source":"text|pcm","device_id":"...","fatal":bool}
 *                     ABI2 adds stream_id/source/device_id/fatal; ABI1 clients read only
 *                     action/data/code. fatal=true: device open/write/lost, playback entry
 *                     authentication failure, aggregate of all segment failures; fatal=false: recoverable segment errors.
 * PLAYBACK_STATE(2)   {"action":"playback_state",
 *                      "state":"started|paused|resumed|completed|stopped",
 *                      "played_ms":N,"total_ms":N,"stream_id":N,
 *                      "source":"text|pcm","device_id":"..."}
 *                     Emitted for both text playback and PCM push streams; start is not emitted in synthesis-only mode.
 *                     Natural completion emits only completed; stop/preemption emits only stopped; total failure is
 *                     one fatal error followed by stopped; never completed.
 * SEGMENT_PROGRESS(3) {"action":"segment_progress","segment":i,"total":n}
 * COMPLETE(4)         {"action":"complete","segments":n,"audio_ms":N} (start only)
 * DEVICE(5)           {"action":"device","event":"lost|changed","id":"...",
 *                      "name":"...","is_default":bool,
 *                      "reason":"not_available|stream_invalidated|route_changed"}
 *                     Device loss order: device(lost) → error(-32,fatal=true) → stopped;
 *                     Default route change: device(changed), the stream continues and does not stop.
 *
 * Event order: FIFO per handle; on preemption the old stream's stopped precedes the new stream's started (guaranteed per handle;
 * cross-handle is best-effort only). No callbacks after destroy returns.
 *
 * Audio callback (start only): PCM L16 / 16kHz / 16bit / mono; chunk size follows server frames;
 * the pointer is valid only during this callback; PCM is silently dropped when audio_cb is NULL. After stop/complete
 * no further audio callbacks.
 */

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_TTS_H */
