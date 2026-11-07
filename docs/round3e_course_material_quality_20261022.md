# Round 3e: course material ingestion and a new recorded hint comparison

## Product correction from a real PDF

The official NPTEL Financial Accounting syllabus was uploaded through the real
`/ingestion/parse` API and processed by Docling's native PDF text backend. It
produced 227 parsed elements. Context builder 0.1.0 then mislabeled 108 `Lecture No`
rows, 12 week rows and one intended-audience row as 121 glossary candidates.

Builder 0.2.0 recognizes numbered lesson/week labels followed by a colon and keeps
those lines as 120 source-bound topics. Intended-audience/course-outline metadata
is excluded from glossary definitions. The same parsed PDF now produces zero
false glossary entries; it does not contain explicit term definitions. Real
`Assets: ...`, `Week: ...` and `Lecture number: an identifier ...` definitions remain
eligible. The rule is deliberately limited to observed structural labels.

Topic evidence retains exact source spans, document/element identity, page and
additional locations. Reimport verified all 120 topics against the same parsed
source. The builder version is included in the content fingerprint, so new output
gets a different fingerprint. Existing saved packs, review indices and classroom
recipes are not migrated or rewritten. The interface explains this extraction
warning in Chinese.

## Fixed comparison, before evaluation captions were read

- Media: official `mod02lec08.mp4`, publisher `Lec-08.vtt`, same course/speaker as
  earlier accounting trials. This media differs from the certified round 3/3c
  lecture-1 corpus. An earlier unretained probe may have used this media; it is
  new recorded evidence, not a newly discovered speaker.
- Six predetermined starts: 60, 180, 300, 420, 540, 660 seconds; complete caption
  cues within 15 seconds each; 77.34 unique seconds, 208 reference words.
- Frozen plan: two syllabus-derived labels, `Accounting equation` and `Balance
  Sheet`, fixed from page 2 before importing evaluation captions. The developer
  script edited and confirmed two source-bound candidates in the saved 0.1.0
  pack, then bound that exact selection through the real classroom live-plan API.
  Restart preserved the recipe. This is developer curation of real course
  material, not a student upload or independent human review.
- The saved pre-fix course remains the measured source; rebuilding it with 0.2.0
  would change its candidate indices and is deliberately not done during a trial.
- A separate generic 16-label fixture from the prior trial supplies the generic
  role. No hints derive from evaluation captions. Shared metric vocabulary is
  fixed in the plan, and has only three reference occurrences overall.
- All roles use pinned faster-whisper 1.2.1 / CTranslate2 4.8.3 / small CPU int8,
  beam 5, production temperature fallback and timestamp decoding. Warmups are
  excluded. The production killable warm service executes each request with a
  35-second bound; the entire process has a 300-second bound. Role order rotates.

## Outcome: do not promote either hint policy

There were 18 attempts: 17 completed and one generic-role timeout on clip 3.
The outer process exited 0; every attempt and successful receipt was verified and
all report scores recomputed. The timeout remains in the coverage denominator.

The three-role comparison uses the same five commonly completed clips (179 words,
65.49 seconds); it does not count the missing generic output as correct.

| Policy | Completion across all clips | Errors / common reference words | Common WER | Common term recall |
| --- | --- | --- | --- | --- |
| No hints | 6/6 | 15/179 | 8.38% | 1/2 |
| Generic 16 labels | 5/6, 1 timeout | 54/179 | 30.17% | 1/2 |
| Two syllabus labels | 6/6 | 78/179 | 43.58% | 0/2 |

The complete no-hint versus scoped pair also covers all six clips: 17/208 (8.17%)
versus 80/208 (38.46%), with term recall 2/3 versus 1/3. Thus the regression is not
an artifact of the three-way common subset. Both executable quality gates fail.
Narrower/relevant prompts alone are not a demonstrated fix. Keep hints experimental
and disabled by default; do not relabel this iteration as ASR accuracy improvement.

Native timings are shared-host diagnostics. Source edits and file reads occurred
during inference, but the test suite started only afterward. There is no browser
latency or speed-acceptance result. The timeout killed and restarted the worker;
the log includes a multiprocessing shutdown warning about one semaphore, so this
run is not evidence of leak-free endurance. No native model setting was promoted.

## Supporting development and verification

The paired harness now accepts explicit recipes per role, validates complete
role/sample coverage before warmup, and records effective per-role recipe hashes.
Provider calls receive deep copies; mutating a recipe in place is rejected against
the frozen expected recipe. This closes a receipt-validation gap discovered while
preparing distinct-policy trials. Existing CLI behavior remains compatible.

New regression cases cover syllabus metadata, real definitions, exact source spans
and duplicate-topic evidence, plus distinct role policies and recipe mutation.
Targeted tests: 75 passed. Exact full-suite outcomes and integrity hashes are in
`benchmarks/round3e-20261022/validation.json` and the adjacent logs.

No new browser interaction, human reference/accent verification, Chinese semantic
review, 60-minute endurance or hosted deployment is claimed. Round 3 remains
blocked by reference review, term count, independent speaker/source coverage and
quality. Next: expand independent audio and course-material coverage; prepare the
round 4 bilingual/summary review set without treating it as human-approved.

Source review: official course/syllabus and NPTEL FAQ were checked on 2026-10-22.
The footer states CC BY-NC-SA with no version specified. Assets are used only for
local noncommercial evaluation; no raw media, captions or PDF are redistributed or
used for training. Source URLs, checksums, scripts and derived metrics are archived.
