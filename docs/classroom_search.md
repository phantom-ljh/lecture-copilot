# Whole classroom original-text retrieval and time-range catch-up

Open a closed classroom capture, select its ASR language collection, then use
“整堂课查找原文／中文 · 按时间补听”, with the default original-transcript scope. No new ASR, translation or model call is made.
An empty query browses saved nonblank original segments. A query matches a literal
substring within one segment; only ASCII A–Z ignore case. Chinese and other
characters match exactly. Matches are ordered by chunk sequence and original
segment index, not relevance. Queries do not join words across segments or chunks.

Optional times use the saved classroom timeline: `chunk.start_sample / 16000`
plus the original local segment timestamp. Ranges are half-open `[start, end)`;
segments overlapping a boundary retain their complete text and timestamps and
show a boundary warning. A zero-duration segment is included only when its point
lies inside the range. Results offer original-chunk audio seeking, including a
warning when timestamps were recovered. Interrupted recordings remain explicitly
marked; missing transcripts and empty recognition are separately counted.

## API

`POST /api/v1/captures/{capture_id}/transcripts/search`

```json
{
  "language": "en",
  "query": "depreciation",
  "time_range": {"start_seconds": 30, "end_seconds": 60},
  "offset": 0,
  "limit": 20,
  "expected_snapshot_sha256": null
}
```

Language is `en`, `zh` or `auto` and collections remain separate. Time range can
be `null`, must be finite and ordered, and cannot exceed saved audio duration.
Query maximum is 200 characters; outer Python whitespace is removed and control
characters / invalid Unicode are rejected. Pagination limit is 1–25, default 20;
offset is 0–1,200,000. Unknown request fields are rejected.

The schema-version-1 `classroom_transcript_search` response includes the capture,
normalized request, complete chunk coverage, total match count, current page hits,
and full original transcripts for only the chunks referenced on that page. Hits
preserve text, original segment indices, global times, source result hashes,
range-boundary and timestamp-recovery flags. The browser independently checks
source/audio bindings, each hit against its full source, order, matching, bounds,
and the snapshot metadata digest before displaying or exporting the page.

A SQLite read transaction validates the entire selected transcript collection,
even after the page is filled. The snapshot SHA-256 covers canonical sorted JSON
of `{capture, language, coverage}`. Pass it as `expected_snapshot_sha256` on
later pages: a changed collection returns 409 and the UI clears the old page.
It is a consistency fingerprint, not an authenticity signature. Hit counts on
unreturned source chunks are server-derived, not recomputed by the browser.

Reads are bounded to 32 MiB of stored transcript JSON and 8 MiB per response;
requests exceeding either budget return 413 without partial results. A smaller
page can reduce response size; it cannot reduce the whole-collection scan budget.
Open captures / stale snapshots return 409; missing captures return 404;
invalid requests or time ranges return 422; corrupted saved sources fail closed.
Private responses, including validation failures, use `Cache-Control: no-store`.

JSON download contains the validated current page and its sources, not a
whole-class export or an archive-import format. Cancelled or late results are
never displayed/exported. Language, query, range or capture changes clear the
previous result. Concurrent classroom mutations are disabled while waiting.

This is literal retrieval of unverified ASR output, not a semantic summary,
correction, proof of speech accuracy, or stitched continuous playback.

Choose the saved-Chinese scope for [bilingual chunk retrieval](classroom_bilingual_search.md).
It uses a separate endpoint and explicit whole-chunk alignment; the original
segment search contract above is unchanged. Switching scope clears the old page.

The same panel offers a [whole-class original excerpt overview](classroom_overview.md)
with a separate bounded request and explicit time-distributed selection policy.
