/**
 * @file mspeech_screen.h
 * @brief libmspeech_screen (mspeech-screen) C ABI v1: screen capture and display/window enumeration
 *        (macOS / Windows; capability APIs short-circuit with -26 on other platforms).
 *
 * All return values are int32 error codes: 0 on success, negative on failure (see mspeech_errors.h);
 * the failure reason can be read via mspeech_screen_last_error(). Codes actually used by this library:
 *   -13 invalid argument (NULL / non-UTF-8 / invalid JSON / unknown display/window /
 *       region out of bounds / w*h*4 overflow or > 2 GiB);
 *   -25 output buffer too small (including trailing NUL; zero bytes written to both pixel and JSON buffers);
 *   -26 platform not supported (not macOS/Windows, or virtual on macOS, or
 *       region_below_window on Windows);
 *   -30 system/capture failure (CGDisplay/CGWindowList/CGImage, GDI/DPI/DWM failure,
 *       captured size does not match request);
 *   -33 insufficient permission (macOS Screen Recording not authorized);
 *   -99 FFI boundary panic fallback.
 *
 * Coordinate spaces (contract §4.4):
 *   1. display-native global: macOS logical points (top-left, CGDisplayBounds);
 *      Windows physical pixels (virtual desktop may be negative);
 *   2. display-local physical pixels: x/y/width/height of the capture region,
 *      range 0..pixel_width/0..pixel_height;
 *   3. virtual-screen physical pixels: Windows virtual mode only (SM_*VIRTUALSCREEN).
 *
 * Pixel contract: all capture output is packed RGBA8, top-left origin, stride = width*4,
 * alpha is always 255, no row padding; BGRA→RGBA conversion and row-padding removal are done by the SDK.
 *
 * Threading model: all APIs are callable from any thread and block synchronously; no main-thread requirement.
 * Windows GDI/DC access is serialized by an in-library mutex. macOS hosts must grant Screen Recording;
 * the SDK only preflights (CGPreflightScreenCaptureAccess) and does not prompt.
 */

#ifndef MSPEECH_SCREEN_H
#define MSPEECH_SCREEN_H

#include <stdint.h>

#include "mspeech_errors.h"

#ifdef __cplusplus
extern "C" {
#endif

/** ABI version (value returned by mspeech_screen_abi_version). */
#define MSPEECH_SCREEN_ABI_VERSION 1

/**
 * @brief Return the ABI version number.
 * @return Always returns 1 (MSPEECH_SCREEN_ABI_VERSION).
 */
int32_t mspeech_screen_abi_version(void);

/**
 * @brief Read the most recent error text (UTF-8, NUL-terminated, truncated at character boundaries).
 * @param buf output buffer; must not be NULL when len > 0.
 * @param len buffer size in bytes.
 * @return number of bytes written (excluding trailing NUL); returns -13 for invalid arguments.
 */
int32_t mspeech_screen_last_error(char *buf, int32_t len);

/**
 * @brief Query screen recording permission (no prompt, callable from any thread).
 *
 * Output JSON (NUL-terminated):
 *   {"screen_recording":"granted|denied|unknown"}
 *
 * - macOS: CGPreflightScreenCaptureAccess(); below macOS 10.15 this permission item does not exist and is treated as
 *   granted; permission changes usually take effect only after restarting the app.
 * - Windows: always "granted" (no TCC gating; DRM/protected content may return black frames instead of an error).
 *
 * @param out_json output buffer; must not be NULL (-13).
 * @param out_len buffer size in bytes; negative value -13; if JSON + NUL does not fit, -25 with zero bytes written.
 * @return 0 on success; -13 invalid argument; -25 buffer too small (zero bytes written); -26 platform not supported.
 */
int32_t mspeech_screen_check_permissions(char *out_json, int32_t out_len);

/**
 * @brief Display list JSON (NUL-terminated); buffer too small gives -25 with zero bytes written.
 *
 * Output:
 * {
 *   "coordinate_space": "logical_points",   // Windows: "physical_pixels"
 *   "virtual": {"x":...,"y":...,"width":...,"height":...},
 *   "displays": [{
 *       "id": <uint64>, "index": <int>, "name": <string>,
 *       "bounds": {"x":...,"y":...,"width":...,"height":...},
 *       "pixel_width": <int>, "pixel_height": <int>,
 *       "logical_width": <double>, "logical_height": <double>,
 *       "scale_factor": <double>, "rotation": <int>,
 *       "is_primary": <bool>, "mirrored": <bool>
 *   }],
 *   "dpi_awareness": "per_monitor_v2|system|unaware"   // Windows only; omitted on macOS
 * }
 *
 * - macOS: bounds are CGDisplayBounds logical points; pixel_* come from CGDisplayMode;
 *   virtual is the union of all display bounds; name is a compatible value such as
 *   "Built-in Display"/"Display N".
 * - Windows: coordinates/sizes are physical pixels under PMv2; scale_factor = GetDpiForMonitor/96;
 *   logical_* = physical/scale; rotation comes from EnumDisplaySettings (0/90/180/270).
 * - id is CGDirectDisplayID on macOS and HMONITOR on Windows; do not persist index,
 *   resolve id from index at session start.
 *
 * @param out_json output buffer; must not be NULL (-13).
 * @param out_len buffer size in bytes; negative value -13; insufficient -25 with zero bytes written.
 * @return 0 on success; -13; -25; -26; -30; -99.
 */
int32_t mspeech_screen_get_displays(char *out_json, int32_t out_len);

/**
 * @brief Window list JSON (NUL-terminated); buffer too small gives -25 with zero bytes written.
 *
 * @param options_json NULL / empty string → defaults:
 *   {"layer":0,"on_screen_only":true,"exclude_own_app":false,
 *    "bounds":"window","include_titles":true}
 *   - layer: filter window layer (on Windows only layer 0; non-zero returns an empty list);
 *   - on_screen_only: macOS uses OnScreenOnly; on Windows the contract always filters invisible/minimized windows;
 *   - exclude_own_app: exclude windows of this process;
 *   - bounds: "window" by default (Windows GetWindowRect / macOS CGWindow bounds);
 *     "extended" uses Windows DWMWA_EXTENDED_FRAME_BOUNDS (same on macOS);
 *   - include_titles: when false, title is always an empty string (avoids read overhead on macOS without permission).
 *   Unknown fields are ignored; invalid JSON/value → -13.
 *
 * Output:
 * {
 *   "coordinate_space": "logical_points",   // Windows: "physical_pixels"
 *   "z_order": "front_to_back",
 *   "windows": [{
 *       "id": <uint64>, "pid": <int>, "owner_name": <string>,
 *       "bundle_id": <string>, "process_path": <string>, "title": <string>,
 *       "layer": <int>, "alpha": <double>, "on_screen": <bool>,
 *       "bounds": {"x":...,"y":...,"width":...,"height":...},
 *       "display_id": <uint64>, "is_own_app": <bool>,
 *       "bounds_kind": "window|extended"
 *   }]
 * }
 *
 * - macOS: CGWindowListCopyWindowInfo (excluding desktop elements); z-order front-to-back;
 *   bundle_id/process_path are filled in via NSRunningApplication; without Screen Recording,
 *   title may be empty. display_id is the display containing the window center, or 0 if not found.
 * - Windows: EnumWindows z-order; filters out invisible, minimized, WS_EX_TOOLWINDOW and
 *   DWMWA_CLOAKED; bundle_id is always empty; owner_name is the process executable stem.
 *
 * @param options_json NUL-terminated UTF-8 or NULL.
 * @param out_json output buffer; must not be NULL (-13).
 * @param out_len buffer size in bytes; negative value -13; insufficient -25 with zero bytes written.
 * @return 0 on success; -13; -25; -26; -30; -99.
 */
int32_t mspeech_screen_get_windows(
    const char *options_json, char *out_json, int32_t out_len);

/**
 * @brief Capture the screen as packed RGBA8 (top-left, stride=width*4, alpha=255).
 *
 * request_json (NUL-terminated UTF-8):
 *   {"mode":"display","display_id":69733248}
 *   {"mode":"region","display_id":69733248,
 *    "x":100,"y":200,"width":400,"height":300}
 *   {"mode":"region_below_window","display_id":69733248,
 *    "window_id":123,"x":100,"y":200,"width":400,"height":300}
 *   {"mode":"virtual","x":-1920,"y":0,"width":5120,"height":1440}
 *
 * - region/region_below_window coordinates are display-local physical pixels and must satisfy
 *   0 <= x, 0 <= y, x+width <= pixel_width, y+height <= pixel_height;
 * - virtual is Windows virtual-screen physical pixels (x/y may be negative); macOS → -26;
 * - region_below_window is macOS only: uses CGWindowListCreateImage's
 *   OnScreenBelowWindow to exclude the specified window (own panel); on size mismatch/failure, falls back to full-screen capture +
 *   crop and reports excluded=false; Windows → -26;
 * - display captures the entire display's pixels; meta x/y are 0, width/height are the pixel dimensions.
 *
 * Output parameters:
 * - out_rgba: pixel buffer; NULL or out_len < 0 → -13;
 * - out_len: byte count; if smaller than required w*h*4, returns -25 with zero pixels written,
 *   and (if non-NULL) *out_required = required byte count;
 * - out_width/out_height/out_stride/out_required: may be NULL; written on success,
 *   *out_required is the required byte count;
 * - out_meta_json: may be NULL; non-NULL and meta_len < 0 → -13; insufficient capacity
 *   (meta JSON + NUL) → -25 with zero pixels written. Written on success:
 *   {"mode":"...","display_id":...,"x":...,"y":...,"width":...,
 *    "height":...,"stride":...,"excluded":true|false,
 *    "coordinate_space":"display_pixels|virtual_pixels"}
 * - meta_len only applies when out_meta_json is not NULL.
 *
 * Argument/buffer validation precedes permission preflight and capture: without Screen Recording permission, out-of-bounds regions,
 * unknown displays, and undersized pixel buffers still return -13/-25 respectively, not -33.
 *
 * @return 0 on success; -13; -25; -26; -30; -33; -99.
 */
int32_t mspeech_screen_capture_rgba(
    const char *request_json,
    uint8_t *out_rgba, int32_t out_len,
    int32_t *out_width, int32_t *out_height, int32_t *out_stride,
    int32_t *out_required,
    char *out_meta_json, int32_t meta_len);

#ifdef __cplusplus
}
#endif

#endif /* MSPEECH_SCREEN_H */
