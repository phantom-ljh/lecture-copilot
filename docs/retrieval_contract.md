# Course retrieval — M3A

Retrieval operates on a single saved course snapshot. It uses the latest review
for each original glossary/acronym index and keeps original evidence intact.
`CourseRetriever` is a replaceable protocol; `LexicalCourseRetriever` requires no
model, embedding service, external database or network request. A small in-memory
lexical view is rebuilt per call from the saved record, so a review cannot leave
an obsolete persistent index behind.

## Search

`POST /api/v1/courses/{course_id}/search` accepts:

```json
{"query": "asset cost", "expected_version": 2, "limit": 10, "include_candidates": false}
```

Query length is 1–300 characters, limit 1–20, expected version at least 1.
Blank queries, punctuation-only queries, unknown fields and invalid limits return
422. Missing courses return 404; a changed version returns 409. Queries use a JSON
body rather than URL query parameters. Responses request no caching.

Default search includes confirmed glossary/acronyms and explicitly extracted
headings/formulas. `include_candidates=true` also searches unreviewed candidates,
clearly labeled `candidate`. Confirmation is determined by saved review history,
not by trusting the original pack's `review_required` flag.

Matching is deterministic: Unicode NFKC normalization, case folding, whole word
or number tokens, and adjacent Chinese character pairs. Isolated Chinese characters
remain individual tokens; a single character does not match inside a longer Chinese
run. There is no stemming, synonym expansion, fuzzy spelling, semantic inference
or generated answer. Multiple-word queries use OR matching and can match only
some query tokens; matched tokens are returned explicitly. Punctuation/formula
operators are not searchable. Long Chinese runs are not linguistically segmented.

Each matched label token adds 4 ranking points; each matched value token not
already matched in the label adds 1. An exact normalized label match adds 12.
Confirmed entries precede other entries only when scores tie; remaining ties use
stable category/source order. Scores are ranking points, not probabilities or
measured relevance accuracy. An unrelated confirmed entry never becomes a result.

Response contains course ID/version, original content fingerprint, retriever name,
query, total match count and bounded hits. Each hit includes original category/index,
effective label/value, original label/value, status (`confirmed`, `candidate`,
`extracted`), matched tokens, score and unchanged original evidence. Only current
label/value text is indexed: old review values and original quotations are not
search text for a renamed/redefined entry. Quotes remain available for verification;
a human-edited definition need not appear in its original quote.

This searches structured pack entries, not every paragraph or the original file.
Conflicting definitions remain independent results. No cross-course search or ASR
transcript correction is performed.

## Current phrase hints

`GET /api/v1/courses/{course_id}/phrases?expected_version=2` returns versioned phrases
built from latest confirmed glossary labels, confirmed acronym labels/expansions,
and extracted heading names. Unreviewed glossary/acronym candidates and formulas
are omitted. Confirmed phrases have priority over headings; case/Unicode-equivalent
phrases are deduplicated and whitespace is collapsed. At most 200 phrases, each
at most 120 characters, are returned. `long_phrase_skipped` and
`phrase_hints_truncated` make budget exclusions visible.

Original `original_pack.asr_phrase_hints`, fingerprints and exports are unchanged.
The workspace exposes the current reviewed hints separately from original extracted
hints. Neither list is yet connected to an ASR engine or a measured accuracy claim.

## Verification

Deterministic tests cover candidate opt-in, latest-review replacement, unchanged
multi-location evidence, ranking ties, token boundaries, Unicode/Chinese matching,
empty results, result/hint budgets, deduplication, missing courses, version conflicts
and course-scoped searches. Chromium tests exercise real upload/save/review/search,
source quotes, HTML-safe candidate rendering, current hints, mobile width,
late-response cancellation and recoverable stale-version errors.

Next: semantic/document-chunk retrieval and benchmarked audio integration.
