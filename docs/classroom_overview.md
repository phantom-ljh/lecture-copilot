# Whole-class original excerpt overview (M4O)

Open a closed classroom recording, choose its ASR collection, and select
“整堂课重点原句概览” in the classroom search panel. Choose at most 6, 12 or 24
original sentences and optionally restrict the saved-audio time range. No new ASR,
translation or generative model call is made. The overview is generated from the
current saved original transcripts; it does not require previously saved per-chunk
notes. It does not rewrite, correct, join, translate or synthesize speech.

## Selection and limitations

The deterministic `time-buckets-cues-v1` policy divides the selected audio time
span into as many buckets as the requested maximum. Each nonempty bucket contributes
one highest-scoring original segment. Remaining slots use the highest-scoring
unselected candidates; ties prefer earlier audio sequence and original segment
index. Results return in source order. Surface score is:

- 20 for an English cue (`means`, `defined`, `definition`, `remember`, `must`,
  `therefore`, `not`, `never`), matched as a case-insensitive word;
- 10 when the text contains a decimal digit;
- whitespace word count, capped at 20.

These are selection heuristics, not inferred semantic importance. Cues are English;
other ASR languages still use time distribution, digit and word-count heuristics.
An unselected sentence can be important, and repeated/redundant sentences can be
selected. Missing transcripts and interrupted recording can omit relevant speech.
The UI explicitly shows eligible/omitted counts and missing/empty chunk coverage.
This does not complete abstractive classroom summaries or native quality evaluation.

Each excerpt preserves the exact original text/index, source hash and global ASR
times (`chunk.start_sample / 16000 + local timestamp`). Half-open ranges include
overlapping whole sentences and disclose boundary crossings; point segments must
lie inside the range. Whole-class selection excludes point segments at the audio
end. Original timestamp-recovery flags are retained. Audio seeking reuses the
verified original-chunk playback. ASR text and timing still need human review.

## Private API and verification

`POST /api/v1/captures/{capture_id}/overview`

```json
{
  "language": "en",
  "time_range": null,
  "max_highlights": 12,
  "expected_snapshot_sha256": null
}
```

Language is `en`, `zh` or `auto`; collections remain separate. The maximum is a
strict integer 1–24; unknown request fields are rejected. Optional ranges must be
finite, ordered and within saved audio duration. The schema-1 response includes
kind `classroom_extractive_overview`, method, request/capture, complete coverage,
eligible/omitted counts, selected hits and full transcripts for only selected
source chunks. Empty or missing speech returns an empty overview, not invented text.

One SQLite read transaction checks every original source, including chunks outside
the range and after the selection is full. It retains only bounded candidate IDs
and scores, then rereads selected source evidence in the same snapshot. Candidate
state is at most twice the requested maximum; original class text is not concatenated
into a synthetic transcript. The existing ASR/audio/source checks apply unchanged.
Stored transcript JSON is bounded to 32 MiB before decoding; response is bounded
to 8 MiB. Exceeding either budget fails with 413, without partial results.

The snapshot SHA-256 uses the original-search `{capture, language, coverage}`
metadata digest. An expected stale snapshot returns 409. It establishes consistency,
not signed authenticity. The browser verifies request/count bounds, source/audio
bindings, every projected sentence/time/flag against its complete transcript,
source order and snapshot metadata before display/export. It cannot recompute the
server's ranking or eligible count over unreturned source chunks.

Open recordings return 409, missing captures 404 and invalid ranges/requests 422;
corrupt sources fail closed. Private responses, including errors, use no-store.
The UI has explicit cancellation and a 60-second request bound; late results are
never published. Recording, language, range, maximum or scope changes clear results.
Conflicting classroom actions are disabled while waiting. Reloading can regenerate
an overview from saved originals without an available native model.

Download exports the validated overview and complete selected source evidence as
private JSON, not a whole-class transcript or archive-import format. Audio remains
separate. Deterministic backend/cross-runtime and browser tests use generated audio
and synthetic transcripts; they do not measure lecture comprehension or ASR quality.
