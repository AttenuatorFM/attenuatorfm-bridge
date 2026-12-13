# Changelog

## 1.0.2

- **Ignore Wired AUX / Local Audio Inputs on Cast Speakers:** Hardware local-input pseudo-Cast sessions (`BDC14BAC` / `Local Audio` / `AUX` / `Optical` / `Line-In`) are excluded from active radio `now_playing` state so TV audio never interferes with casting to other rooms.

## 1.0.1

- **HLS & Multi-Room Cast Reliability:** Added `hlsSegmentFormat: "ts"` hints for `.m3u8` live radio streams on both Home Assistant and Google Cast backends.
- **No More Ghost "Playing" State:** Detect blank Chromecast `CC1AD845` receiver crashes (`session_id` change / `UNKNOWN` state) and prune Home Assistant `unavailable` / `unknown` entities immediately.
- **Self-Healing Cast Recovery:** Automatically re-cast bridge-initiated Cast sessions that drop unexpectedly (bounded to 3 retries per 15 minutes).
- **Starter Preset Update:** Updated default `BBC Radio 1` preset to BBC's official CloudFront Master HLS manifest for rock-solid multi-room playback.
- Zero breaking configuration changes — your existing add-on options and presets are preserved.

## 1.0.0

- Initial release of the AttenuatorFM Home Bridge Home Assistant Add-on.
