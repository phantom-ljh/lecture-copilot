# MIT public-video native retest — 2026-10-17

Successfully reacquired the complete MIT 8.04 Spring 2013 lecture 2 video,
official VTT and pinned recognition/translation model files through normal public
HTTPS downloads. No network attack, authentication bypass or paid inference was
used. The 187,266,468-byte video is 4,811.989333 seconds long. Every final asset
matches the existing acquisition manifest's exact size and SHA-256.

Source: [Allan Adams, MIT OpenCourseWare, Lecture 2: Experimental Facts of Life](https://ocw.mit.edu/courses/8-04-quantum-physics-i-spring-2013/resources/lecture-2/).
[MIT OCW terms](https://ocw.mit.edu/pages/privacy-and-terms-of-use/) were rechecked.
This is a noncommercial local evaluation under the recorded CC BY-NC-SA-4.0
terms, with attribution; no model training or media redistribution is included.

## Download recovery

A five-second Archive.org connection probe timed out; a subsequent public Range
request with a fifteen-second connection budget succeeded, taking 10.24 seconds
to complete TLS setup. The full video GET then completed in 25.901 seconds.
This is evidence that five seconds can be too short here, not a diagnosis of all
previous failures or of the user's network.

The 215-byte translation config initially hit curl's file-size limit. A bounded
1 MiB transport allowance successfully retrieved the exact pinned 215-byte file.
The reusable acquisition tool now allows that floor for small redirect responses,
while still enforcing exact final size and SHA-256. Connection budget is fifteen
seconds; total per-file budget remains 180 seconds. Invalid partial files are
still rejected and removed.

The large ASR weights reused an incomplete download through standard HTTP Range;
only the fully reconstructed file with the expected hash was accepted.

## Two-minute native cadence comparison

The current Whisper-small and OPUS English-to-Chinese providers ran on CPU int8,
two threads each. Both trials used the same first 120 seconds and 315 normalized
publisher-reference words; order alternated 5/15 then 15/5 seconds. Warmups were
excluded. Runtime/package versions and raw numeric reports are committed below.

| Chunk size | Publisher-caption WER, both trials | Mean ASR + translation processing | Simulated mean first-sample wait |
| --- | --- | --- | --- |
| 5 seconds | 9.84% (31 / 315 edits) | 2.11 / 2.42 seconds | 7.11 / 7.42 seconds |
| 15 seconds | 5.40% (17 / 315 edits) | 2.71 / 2.98 seconds | 17.71 / 17.98 seconds |

WER uses a single concatenated 120-second hypothesis against publisher cues
assigned to that interval; it is not mean per-chunk WER. Publisher cues can still
cross interval boundaries and have not been personally checked against audio.
WER is not a percentage of correctly translated meaning. The simulated wait adds
collection and a sequential queue to measured processing; it is not browser timing.

This sample shows a concrete quality/collection-delay tradeoff. It does not
support shortening all formal chunks or claiming commercial acceptance.

## Native staged preview and candidate

Both baseline and aligned preview completed actual HTTP loopback TCP runs with
native ASR and translation. Initial baseline cold English/bilingual frames took
3.62 / 4.41 seconds after request start. Its three warm fresh windows took
1.93–2.60 seconds for English and 2.05–2.74 seconds for bilingual completion.
These exclude audio collection and real client/HTTPS transport. Aligned final
duplicate reuse was 0.005 seconds; duplicate cache timing is not fresh inference.

A further ABBA smoke used the actual default-off preview temperature-zero option,
with two runs per policy on the same first twelve seconds. All five paired frame
text hashes matched in each trial (four unique windows, with a duplicate).
Warm fresh English means were 1.94 vs 1.90 seconds, then 2.05 vs 2.11 seconds.
That small noisy smoke shows no consistent timing benefit. Small fixture tests
also overlapped part of the second candidate run; do not interpret its timings
as a controlled causal estimate. Keep the feature disabled by default.

The full-hour selection run completed all fourteen existing fifteen-second
windows spread across the first hour (210 seconds of unique audio). It used
the same provider option as preview and alternating paired order, with no
concurrent fixture-test run. All fourteen transcript hashes matched.

| Policy | Total ASR service time | P95 / maximum | Segmented publisher-caption WER |
| --- | --- | --- | --- |
| Native fallback | 42.50 seconds | 8.31 seconds | 23.16% |
| Temperature zero | 42.39 seconds | 8.53 seconds | 23.16% |

The total difference is only 0.26%, and the candidate's tail is slightly slower.
This run does not reproduce the earlier 16–23% reduction; it provides no basis
to enable the candidate by default. It is one paired run, not a confidence
interval. The segmented WER uses cue-midpoint assignment and includes boundary
effects, so it must not be compared directly with the concatenated two-minute
WER above or described as human semantic accuracy.

The hour WAV contains exactly 57,600,000 mono 16 kHz samples. Its current SHA-256
is recorded in the summary; it differs from the historical WAV hash, so the
historical canonical WAV is not claimed to have been reproduced byte-for-byte.
The video and caption assets do match their historical hashes. This is
sampling across an hour, not one-hour continuous endurance.

## Evidence and limits

Files under `benchmarks/public-caption-sources/` with prefix
`mit-804-lecture2-retest-20261017-` contain acquisition receipts, environment,
one-command completion status, baseline/aligned previews, the two-minute cadence
comparison, and candidate smoke results. Reports contain hashes/counts/timings,
not spoken transcripts. Media and model binaries are excluded from git.

The current CTranslate2 runtime is 4.8.3; the earlier acquisition used 4.8.2.
Do not attribute differences from older reports solely to code changes.
Production decoding/cadence defaults remain unchanged. Browser end-to-end
latency, Chinese semantic quality, Indian-accent generalization and one-hour
live endurance remain unverified.
