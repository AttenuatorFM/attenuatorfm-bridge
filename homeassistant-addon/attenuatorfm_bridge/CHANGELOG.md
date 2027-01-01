# Changelog

## 1.1.0

- **Local Program Timer (`/api/schedules`):** Schedule multiple concurrent radio wake-ups across Google Cast, Home Assistant `media_player.*`, and Sonos speakers using any of the 48,000+ stations in AttenuatorFM — with Gentle Wake-Up Fade-In (`8% → target`), Vacation Pause All, and instant `Test Now`.
- **Optional `bridge_timezone` Configuration:** Override the bridge scheduler timezone (e.g., `Europe/Berlin`, `America/New_York`) directly in the Add-on Configuration tab, or leave blank to use your host's local timezone.

## 1.0.4

- **Respect Voice & Google Home Stops (Strict Crash-Only Self-Heal):** Fixed an issue where stopping a Chromecast/Nest speaker via Google Assistant / Gemini voice commands (*"turn off the radio"* / *"pause"*) could trigger automatic playback recovery 5–20 seconds later. Self-healing now triggers strictly on genuine `CC1AD845` stream faults (`ERROR` / `FINISHED` / blank OOM relaunch) and never fights intentional stops or app switches.

## 1.0.3

- **New Add-on Configuration Options:** You can now toggle `ignore_local_audio_inputs` (default `true`), set a comma-separated `ignore_speakers` denylist across all backends (e.g., `TV Speaker Left,TV Speaker Right`), and toggle `cast_self_heal` (default `true`) right in the Home Assistant Add-on Configuration tab.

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
