---
name: record-interactive-screencasts
description: Build self-running, self-recording browser demos with a choreographed cursor, real interface actions and optional narration or music. Use for automated product screencasts, offline single-HTML prototype tours, or animated web presentations recorded as video. Provides practical guidance, a reusable recording engine, audio controls and FFmpeg compression.
---

# Interactive Screencasts

Use this skill as a collection of practical ideas and starting points. Adapt the scenario, duration, quality and audio to the task; numerical values below are examples, not mandatory settings. The basic approach is a repeatable tour of a live web interface with two modes: preview and preview with recording.

Communicate with the user in their language. Localize the recorder's launcher, buttons, settings, status messages and instructions accordingly. Use the user's preferred content language for the demo interface, narration, captions and other on-screen text; default to the conversation language unless a different preference is clear. Honor explicit language choices for the product or target audience. This skill being written in English does not make English the output language. Treat engine error strings as technical diagnostics and present user-facing errors in the appropriate language.

## Choose one of three approaches

| Approach | What to prepare |
| --- | --- |
| An existing application, including one with a backend | Add a separate demo/recording mode to accessible source code, or an authorized module on the page. Keep the working interface and its actual handlers. Use test data and a test environment for actions that change data. |
| A prototype or visual concept | Produce one self-contained HTML file with embedded code, CSS, fonts, images, data and any selected audio tracks. Remove external imports, downloads and dependencies on modules that cannot run through file://. |
| A presentation instead of slides | Build HTML scenes on a shared timeline: entrances, page turns, camera movements/transitions, and optional music or narration. Record them using the same mechanism. |

Do not assume access to an arbitrary third-party site's DOM: source access, an integration or another authorized mechanism is needed. Respect same-origin, iframe and CSP restrictions; do not attempt to bypass browser protections.

If the agent's cloud environment cannot record a video stream, still offer this approach: the agent builds the recorder, and the user runs it in their own desktop Chrome/Edge and grants capture permission. These are separate capabilities. Do not declare the task impossible solely because cloud screen recording is unavailable.

## Choreograph a short visual tour

1. For a short teaser, consider roughly 4–7 expressive actions over 30–60 seconds. Show the interface's space, movement, hover effects, opening a detail view, working with a document/chat, and a calm final shot. Avoid trying to explain every feature.
2. Operate actual interface elements and application handlers. In React, use application state, input events and handlers rather than replacing the DOM directly. Add stable selectors and explicit demo hooks where they improve reliability.
3. Use a shared timeline, for example `performance.now()`, and wait for elements and transitions to become ready. When the backend is slow, extend the tour: shift subsequent actions and narration by the waiting time instead of rushing clicks to catch up. Bound the wait if an element never appears.
4. Draw a separate cursor overlay with `pointer-events: none`, smooth easing and a brief click pulse. Synthetic movement does not create real CSS `:hover`; use shared hover classes/handlers to demonstrate the same effects.
5. Measure `getBoundingClientRect()` again before each movement and scroll the relevant container as needed. Wait for fonts, images and initial layout to settle. Do not cache screen coordinates for the entire video.
6. Support resetting to a known initial state, Esc cancellation, repeated runs and timer/animation cleanup. Give each run its own `AbortController` or identifier; callbacks, pending waits and narration from a cancelled run must not alter the UI or close the next run's resources. Isolate demo data from working data. Do not perform real sends, payments or other irreversible actions just to film them.

For a simulated chat, an example pacing is a pause of about 560 ms followed by small text batches over roughly two seconds, with a blinking cursor. Update through `textContent` or application state, preserve spaces and line breaks, and avoid rebuilding the entire panel for every batch. Reveal source links and answer actions after completion. Cancel streaming when resetting or changing the current object; never carry the previous answer into another object. Leave time for the answer and a short reading pause before the next action. Do not present a prepared reply as a connected AI model.

## Implement recording

Offer two localized buttons before starting: **Preview without recording** and **Record video**. Hide settings and utility controls during the video; restore them only after recording has stopped and finalized.

Call `navigator.mediaDevices.getDisplayMedia()` directly from the user's click handler, **before the first await**. If audio is needed, also call `AudioContext.resume()` in that user gesture, but start playback only after codec selection. Handle asynchronous failures and close audio resources if source selection is cancelled. Permission and source selection require user interaction. Prefer the current tab and show its exact title. Do not request microphone or system audio for a prepared soundtrack.

```js
const capturePromise = navigator.mediaDevices.getDisplayMedia({
  video: {
    width: {ideal: Math.round(innerWidth * (devicePixelRatio || 1))},
    height: {ideal: Math.round(innerHeight * (devicePixelRatio || 1))},
    frameRate: {ideal: 60}, cursor: 'never'
  },
  audio: false, preferCurrentTab: true, selfBrowserSurface: 'include'
});
```

Use HTTPS, localhost or a local file supported by the browser. Provide a local static-server fallback for file://. Check API availability and report the actual failure reason. If the user selects a window or screen, explain that surrounding content may appear in the recording; do not end the recording silently.

For tab recording, normally pass the **original captured video track directly** to `MediaRecorder`, optionally adding a Web Audio track. This avoids an extra canvas scaling step or added borders. Where supported, use `resizeMode: 'none'` and `videoTrack.contentHint = 'detail'`. For a high-quality source, up to 60 fps and 60–160 Mbps can be useful starting points, but choose settings for the frame size, computer and task. The supplied engine tries codecs at the selected bitrate; explicitly choose a different target when needed, without presenting changed settings as unchanged.

Optionally use [assets/recording-engine.js](assets/recording-engine.js) as a regular script before the recorder controller, or embed its contents in the single HTML file:

```js
const options = await FilmRecorderEngine.choose(stream, {
  bitrate: targetBitrate, signal: abortController.signal
}); // A short real recording probe; its frames are discarded.
const session = FilmRecorderEngine.session(stream, options);
session.start();
// Start audio and choreography from one time origin; handle cancellation/errors.
const chunks = await session.stop();
const video = new Blob(chunks, {type: session.mime});
```

`session.stop()` waits for final data and rejects empty output or encoder errors. To deliberately retain a nonempty failed/partial take, use `session.stop(6000, {allowPartial: true})`, inspect `session.error` and clearly label the result as partial; do not promise it will play. Determine MIME from the actual recorder/data rather than assigning WebM to an unknown container.

Retain these important technical practices:

- `isTypeSupported()` is only a preliminary check. An encoder can fail after `start()`, on its first frame. Make a short real recording and check for nonempty data, then create a **fresh** recorder for the actual video. Do not discard initial chunks from a finished MP4/WebM to trim its start: this can corrupt the container.
- Prefer MP4 with a browser-negotiated profile, followed by WebM VP9/VP8 and browser defaults. Avoid hardcoding a level such as `avc1.640033`, which may not suit Retina/4K capture. Handle synchronous/asynchronous failures, empty output, the capture source ending and user cancellation.
- Do not automatically abort on `resize`: sharing controls or entering fullscreen can change the viewport immediately after capture permission. Let the window settle and measure layout again.
- Monitor `session.error` in the controller during the tour and stop choreography if encoding fails. Wait for the final `dataavailable` and `stop` events **before** creating the Blob. Then stop capture/audio, restore the launcher, download the file and keep a fallback link with a player. Clearly report partial recordings.
- Close the AudioContext, stop tracks, and clean up timers/object URLs across repeated runs. Do not release the capture stream before final data arrive.

## Prepare optional audio

Use narration and music together, either track alone, or no audio. It is convenient to prepare narration in advance through an available TTS service as short lines separated by pauses. One example of a calm, low English voice is Edge TTS `en-US-ChristopherNeural`, rate `-12%`, pitch `-6Hz`. Select the narration language, voice and settings for the specific task.

If both narration and music are needed, keep them separate and route each through its own `GainNode` into a shared mix, then to `createMediaStreamDestination()` and the listening output. Recommend **two volume sliders** on the launcher so the user can choose the balance. Apply the same settings to preview and recording. A premixed file does not allow independent track adjustment.

Embed selected tracks in a self-contained HTML file. Quiet original or licensed instrumental music with gentle fades is usually suitable. Check the balance and avoid clipping; synchronize narration with the tour's actions.

## Resolution and compression

Before recording, show the viewport size in CSS pixels and its DPR; after capture, show actual `track.getSettings()` values (width, height, frameRate). Do not report requested values as achieved values: `videoBitsPerSecond` is an encoder target, while average recorded bitrate can be estimated separately from file size and duration. For 16:9, adjust the window/fullscreen setup beforehand. Tab dimensions, browser zoom, DPR and capture limits affect the result; HTML cannot guarantee exactly 1920×1080 on every computer. Do not introduce hidden scaling just to match that number.

A convenient workflow is to keep a high-quality source and compress a copy separately with FFmpeg, checking the result visually. When the user records locally, provide the command; when the agent has the recording and compression is part of the task, the agent can produce the smaller copy. For example:

```bash
ffmpeg -i "demo.mp4" \
  -c:v libx264 -preset slow -crf 18 \
  -pix_fmt yuv420p \
  -c:a aac -b:a 192k \
  -movflags +faststart \
  "demo_compressed.mp4"
```

Adapt filenames to the task; FFmpeg also accepts WebM input. This command preserves frame dimensions. In one practical example, it reduced a screencast's size by 10–15 times without noticeable visual loss, but results depend on the source; CRF 18 is not mathematically lossless.

## Validate and deliver

After changing the engine, run `node scripts/check-recording-engine.cjs` from the skill directory. These checks cover codec failures, final events and cancellation; they do not replace a browser recording test.

Check the full tour, repeated runs, Esc, unavailable/denied APIs, asynchronous MP4 failure with WebM fallback, final data and playback with audio when used. A successful preview **does not** validate recording. A synthetic video source tests encoding and lifecycle behavior, but not capture permission or tab selection on the user's computer; distinguish these checks honestly.

For a self-contained demo, check that no network dependencies remain and provide the HTML with brief instructions; package a ZIP if the user needs it. If setting a CSP, allow embedded fonts/images and `media-src blob: data:` for audio and the recording player; avoid external imports, local data loading through `fetch()` or ES modules that prevent file:// use. For an existing application, deliver a separate demo mode and launch instructions. Tell the user to select the current tab, move the real cursor to the edge, keep the tab active during the tour, and wait for the download. Preserve previous interface variants unless the user asks to replace them.
