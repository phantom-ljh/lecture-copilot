# Round 3d: explicit lesson term selection

The previous native comparison worsened accounting WER from 7% to 12% with a generic
16-label glossary. This round changes the product's selection flow; it does not
claim that a narrower glossary improves recognition.

## Delivered

- Classroom advanced options list confirmed course glossary/acronym entries. No
  default selection; users select lesson-relevant items before opting into hints.
- Both live-plan creation and closed-capture binding accept `hint_items` source
  references. Server text always comes from the checked course version.
- Explicit selection is all-or-nothing: 1–16 distinct references, confirmed items,
  unique normalized labels and the existing 400-character/120-character budgets.
  Invalid requests do not bind; no implicit substitution, dropping or retry.
- Source order is canonical. Stored recipes keep course/version/fingerprint,
  category/index, label and prompt hash. Restarts use that immutable recipe.
- Course changes clear pending choices; same-version UI state events retain them.
  Recording/processing locks the picker. Existing bound terms are displayed.
- The short-audio tool and legacy clients retain their separate opt-in behavior.
  No native decode settings, default model, raw-text handling or fast-preview guard
  changed. No upstream code was copied and no reverse engineering was performed.

## Verification and limitations

New deterministic coverage exercises terms beyond the old first-16 cap, source
ordering, duplicate/invalid/unconfirmed terms, budgets, API stale versions,
rejected-request non-mutation, immutable binding and restart/service handoff.
The service is synthetic in these tests, not a native ASR inference.
A Node DOM harness checks selection, budget rejection, course switching and locks.
The real HTML asset is served and references the picker.

The first full-suite attempt used the `pytest` console entry point and failed
collection because `tools` was not on the import path. Its log is preserved;
`python -m pytest` is the corrected command.
Playwright 1.58.0 installed, but its Chromium download returned invalid/truncated
archives and exhausted its built-in attempts. There is no browser interaction or
visual QA pass claimed. No new licensed media or weights were restored, and no new
accuracy, latency or human-review result was measured.

See `benchmarks/round3d-20261022/validation.json` and logs for exact outcomes.
Round 3 quality gates remain open. Next evidence must compare a preselected scope
from relevant course material against no hints on independent audio, preserving
failures and checking subject-level regressions, before enabling hints by default.
