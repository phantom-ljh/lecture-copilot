# Round 4g: recover formal classroom translation after overload

Date: 2026-10-25 (Asia/Shanghai). Builds on round4f; draft candidate only.

## Product change

The saved-audio classroom pipeline previously treated translation HTTP 429 as a fatal pipeline error. It now pauses only translation, keeps recognizing saved audio, and retains pending translations in the existing queue count. This applies to serial and bounded-overlap scheduling, not the separate periodic-caption demo.

After the active pump has joined all work, a busy translation can recover twice per pipeline/manual-retry cycle: one-second then two-second delays. These are minimum idle delays, not completion guarantees. New saved audio cannot reset or bypass this budget. Persistent overload leaves a visible translation-stage error and manual retry. Cancel clears the timer. Other stage failures and malformed receipts retain their existing policies.

Recovery rereads persisted progress before submitting any translation. A result saved by another request is reused with existing source/hash checks. No raw transcript is rewritten. A completed recording with paused stages is no longer labeled as completed processing.

Timing-report additions: paused stage names, busy response count, automatic busy recovery count for the current retry cycle, and whether a timer is scheduled. Existing queue counts still include untranslated recognized chunks. These are operational counters, not semantic or whole-course coverage scores.

## Verification

- Scheduler contract: 43 checks pass, including serial/overlap overload isolation, final recording drain, reuse of externally saved results, bounded persistent overload despite new audio, manual recovery, and cancellation.
- New browser scenario exercises one 429, automatic recovery, continued recording, a second chunk, and final saved translation coverage using synthetic providers.
- Full regression: 1600 passed, 23 skipped, 3 warnings in 122.52 seconds. Ruff, dependency check and diff whitespace check pass.
- Browser scenario NOT executed: Chromium was absent; repeated installation downloads were invalid/truncated ZIPs. The browser test and failure logs are retained. A broad standalone Node glob was interrupted; supported scheduler checks run via the repository pytest wrappers.

## Limits and next gate

No native model was evaluated or changed; no external code or new production dependency was added. This is not a real-time latency, semantic accuracy, or one-hour endurance acceptance. The separate periodic-caption demo still pauses on errors. Summary backend configuration and two real one-hour classroom runs remain open. Next: use the existing pipeline report to measure coverage and drain on real audio, and complete free server-side summary configuration and source-bound factual review.
