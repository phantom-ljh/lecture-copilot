# M4H — durable classroom PCM capture

The independent **整堂课录制** panel explicitly starts automatic uploads to the local
service. Capture itself does not invoke ASR, translation or notes, and is not a completed
transcript archive. M4I adds an explicit [post-stop chunk recognition queue](classroom_transcription.md). The original five-minute recorder and its model-dependent
features remain available. The two recorders exclude each other from microphone
ownership within this page; separate tabs/devices are not coordinated.

## Capture and stop contract

- Secure-context microphone access, AudioWorklet and a working 16 kHz AudioContext
  are required. Unsupported formats fail visibly rather than pretending to record.
- The processor averages input channels, clamps to signed 16-bit PCM and emits
  independent canonical mono WAV segments of 160,000 samples (10 seconds, opt-in),
  240,000 samples (15 seconds, default UI)
  or 480,000 samples (30 seconds, long-class option). The selection is fixed during capture.
  It outputs silence rather than monitoring the microphone.
- A stop command first stops accepting input, emits all remaining PCM and then
  acknowledges. The main thread closes the graph, releases tracks, saves the
  tail and waits for an explicit server close receipt. A missing stop acknowledgement
  marks the capture interrupted and discloses an unconfirmed tail.
- Positions are contiguous **captured-sample offsets**, not wall-clock lecture
  positions. No silence is invented for unavailable microphone input, operating
  system sleep or browser suspension. Creation/close timestamps are server storage
  timestamps, not exact microphone start/stop times.
- The processor stops at one hour (360 segments at 10 seconds, 240 at 15 seconds) or
  two hours (240 segments at 30 seconds): 57,600,000 samples (one hour) in
  10/15-second mode or 115,200,000 samples (two hours) in 30-second mode. This is an enforced
  sample-count limit, not a claim that two hours of classroom endurance was tested.
- Uploads are sequential, bounded to 15 seconds per request and retried explicitly.
  On failure, the microphone stops, queued WAVs remain in this page and each can
  be downloaded before retrying or explicitly ending the wait. Storage acknowledgement
  is checked against the uploaded sample count and SHA-256 before removing a queue item.
- Three unacknowledged full segments exhaust worklet credits and stop sampling.
  A stopped processor never resumes on a late acknowledgement. This bounds buffering
  even when the main thread cannot promptly process messages. A normal partial stop
  tail is also retained. There is no unbounded full-lecture Blob in browser memory.
- Cancelled startup releases any microphone granted later. Context/device interruption
  stops capture. Processor failure immediately releases resources and marks the
  unconfirmed worklet buffer unavailable. Page departure releases microphone/graph resources; a best-effort
  unload warning is not a persistence guarantee.

## Persistence and recovery

Separate `captures`, `capture_chunks` and `capture_tombstones` tables share the private
session database. Completed-transcript JSON schemas and audio attachments are unchanged.

| Operation | Contract |
| --- | --- |
| `POST /api/v1/captures` | Caller UUID/title; identical creation retry returns the existing capture; conflicting or deleted identifiers cannot recreate it. |
| `PUT /captures/{id}/chunks/{sequence}` | Raw `audio/wav` body, streamed with a 960,044-byte cap; exact canonical PCM header; contiguous zero-based sequence and derived sample offsets. |
| Identical segment retry | Exact stored-byte equality; succeeds even after close, without double-counting storage or changing audio. |
| New segment after close / out of order | 409; no mutation. |
| `POST /captures/{id}/close` | Expected chunk count plus `completed` or `interrupted`; stale count/state conflicts; identical retry is safe. |
| `GET /captures` | Paged summaries (default 20, max 50); no audio bytes or chunk arrays. |
| `GET /captures/{id}` | At most 360 ordered chunk descriptors with SHA-256 and sample metadata. |
| `GET /captures/{id}/chunks/{sequence}/audio` | Bounded independent WAV; stored bytes/header/hash verified before serving. |
| `DELETE /captures/{id}?expected_chunks=N` | Count-checked transaction, cascaded segment deletion and UUID tombstone. |

Append, close, create, quota and delete mutations use SQLite `BEGIN IMMEDIATE`.
Limits: 1,000 captures, 360 segments per capture and 512 MiB of live capture WAVs,
measured from actual BLOB lengths. Existing completed-archive audio has its separate
512 MiB quota; neither limit guarantees available disk space. All capture API responses,
including handled errors, use `Cache-Control: no-store`; input validation does not
return private input. The database file uses mode 0600. Existing local-service access
controls apply; this adds no account/authentication system.

A refreshed page lists the stored capture and verified playable segments. `open`
means **no confirmed end**, not that another recorder is necessarily alive. Only the
stored sample prefix is recovered. The user may mark an abandoned open capture
`interrupted`; this never fills missing audio or labels it complete. Recording into
an old capture after refresh is deliberately not exposed, so a new take cannot be
silently spliced onto the prior sample timeline.

Replay checks response size/type and SHA-256 before offering the audio. The manifest
export includes sequence/sample metadata and hashes, not audio; download WAVs separately
for a backup. Manifest import, automatic recognition during capture,
course binding remain future work. Whole-class raw transcript JSON/TXT and original
SRT/WebVTT exports are available separately. The explicit
post-stop M4I queue preserves separate raw results for all saved chunks. Deleting
a stored capture does not invalidate audio already downloaded elsewhere.

## Evidence and limits

Deterministic tests cover canonical WAV rejection, exact sample-boundary/partial-tail
behavior, stereo mixing/clipping, worklet credits and two-hour sample ceiling; SQLite
restart, idempotency, corruption, quotas and append/close/delete races; private API and
stream size limits. Chromium uses a fake microphone with a real AudioContext/AudioWorklet
across a 30-second boundary, saves and replays the tail, refreshes and verifies the WAV.
Additional browser cases inject lost upload/close replies, malformed receipts, storage
failures, backpressure, late permissions, microphone denial and context suspension.
These tests do not establish real lecture coverage, real-device endurance, ASR accuracy
or model throughput. No generated or corrected speech text is created here.


## Whole-class audio (M4Q)

After a nonempty recording is closed, **生成／打开整堂课音频** retrieves each saved
chunk serially from the existing private audio API. The browser independently
checks every byte count, SHA-256 and exact canonical WAV header before retaining
its PCM payload. It builds one new canonical header and concatenates payloads in
sample order, without resampling, crossfade, deduplication or synthesized silence.
Stored original chunks remain unchanged. An interrupted recording only includes
its saved prefix; a completed state does not prove that all classroom audio was
captured. Open and empty captures cannot generate a whole-class audio file.

The WAV can be continuously played and downloaded from the existing audio panel.
Its sample timeline matches the original SRT/WebVTT exports. Subtitle attachment
is still manual; the app does not auto-load caption files. Selecting an original
chunk returns the player to chunk mode and clears the whole-file source receipt.

The paired JSON source receipt retains the exact closed capture metadata,
original WAV hashes and sizes, and each PCM payload's byte offset/size in the
output. It is generated from the same pinned client metadata as the WAV; it is
not a hash of the whole output. Recreating each original chunk's canonical header
plus its output PCM slice allows the recorded source hashes to be checked. No
new ASR, translation or inference request is made.

Limits are 360 chunks, 480,000 samples per chunk and 115,200,000 total samples
(two hours, 230,400,044 output bytes, approximately 220 MiB). Hashing materializes
only one bounded source chunk at a time; the full output remains a Blob of verified
payload parts rather than one whole-file ArrayBuffer. Browser Blob storage still
needs space for the output; real-device two-hour endurance is not claimed. The
whole operation waits at most 180 seconds, can be cancelled, and stops on the first
missing/corrupt source. No partial output is made available. There is no automatic
retry loop. Page exit aborts reading and revokes playback URLs. Other classroom
operations are disabled while assembly is in progress.

Closed chunk sources are immutable. Serial requests need not share a SQLite read
transaction: every retained chunk is checked against the pinned manifest. A
concurrent deletion fails a still-pending source request; an already verified
snapshot can be exported without modifying or recreating the deleted recording.

Deterministic tests check exact PCM ordering and offsets, canonical headers, limit
metadata, pinned-source isolation and stop-on-corruption/cancellation. Browser
regressions check actual WAV decoding/duration, JSON receipts, both closed states,
late replies, page exit, disabled open/empty exports and source corruption.
