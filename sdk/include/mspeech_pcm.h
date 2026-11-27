/**
 * @file mspeech_pcm.h
 * @brief libmspeech_pcm (mspeech-pcm) C ABI: decodes device audio packets (Opus / ICO) into PCM.
 *
 * Return values use the boolean semantics of the legacy interface: 1 success / 0 failure (the unified negative error codes are not used).
 *
 * Usage order:
 *   1. Allocate a struct MSpeechPcm and call mspeech_pcm_construct();
 *   2. pcm->init(&pcm, MSPEECH_ENCODE_OPUS, 1) selects the decoder and opens the decoding context;
 *   3. After receiving a device audio packet, call pcm->convert2pcm(&pcm, in, out, &out_len);
 *   4. When finished, pcm->uninit(&pcm) releases the decoding context.
 */

#ifndef MSPEECH_PCM_H
#define MSPEECH_PCM_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Audio encoding type.
 */
typedef enum {
    /** ICO encoding */
    MSPEECH_ENCODE_ICO = 1,
    /** Opus encoding */
    MSPEECH_ENCODE_OPUS = 2
} MSpeechEncodeType;

/**
 * @brief PCM decoding handle.
 *
 * The caller only needs to allocate the memory for the struct; the function pointers are filled in by mspeech_pcm_construct();
 * handle is the internal decoding state and must not be accessed by the caller.
 */
typedef struct MSpeechPcm {
    /** Internal decoding context (opaque, must not be accessed by the caller) */
    void *handle;
    /**
     * @brief Initialize the decoder.
     * @param pcm Pointer to this struct
     * @param encode_type Encoding type, one of MSpeechEncodeType
     * @param channels Number of channels (for Opus, values less than 1 are treated as 1)
     * @return 1 on success; 0 on failure (null parameter, unsupported encoding type, or failure to create the underlying decoder)
     */
    int (*init)(struct MSpeechPcm *pcm, int encode_type, int channels);
    /**
     * @brief Decode one frame of a device audio packet into 16-bit PCM.
     *
     * Input: Opus mono is a fixed 40 bytes per frame (40*channels for multiple channels);
     * Output: at most 320*channels int16 samples; the actual sample count is returned via out_len.
     * For ICO encoding, the input/output lengths are defined internally by the decoder; the output buffer should still be allocated for 320*channels samples.
     *
     * @param pcm Pointer to this struct
     * @param in Input encoded data (uint16 alignment is sufficient; read as a byte stream)
     * @param out Output PCM buffer
     * @param out_len Output: actual number of int16 samples written
     * @return 1 on success; 0 on failure (null parameter, not initialized, or decoding failure)
     */
    int (*convert2pcm)(struct MSpeechPcm *pcm, uint16_t *in, uint16_t *out, uint16_t *out_len);
    /**
     * @brief Release the decoding context (idempotent; does not free the struct itself).
     * @param pcm Pointer to this struct
     */
    void (*uninit)(struct MSpeechPcm *pcm);
} MSpeechPcm;

/**
 * @brief Fill in all function pointers of MSpeechPcm.
 * @param pcm MSpeechPcm instance allocated by the caller.
 */
void mspeech_pcm_construct(MSpeechPcm *pcm);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_PCM_H */
