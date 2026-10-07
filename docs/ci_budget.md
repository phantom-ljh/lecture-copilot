# Local checks and hosted CI usage

Development uses local verification while hosted Actions are blocked. The account
screenshot shows 2,000 included Actions minutes and the full approximately $12
included discount applied; combined with the refused job-start message this is
consistent with exhausted allowance, but is not evidence of a $12 payable balance.
No payment settings or repository visibility are changed.

Draft pull requests now skip all three hosted job groups. Ready-for-review, reopened
or updated non-draft PRs still run the existing full unit, installed-wheel
Windows/macOS/Linux and browser matrices. Main pushes also retain full validation.
An explicit ready-for-review trigger prevents missing checks when a draft is
promoted without a new commit. Concurrency groups by workflow and PR/ref cancel
obsolete runs after a newer update; separate PRs and main do not share a group.
All existing tests and platform coverage remain configured. A skipped job supplies
no validation evidence and is never reported as a test pass.

Before promoting a draft, run appropriate local checks and record exact results
and limitations in its description. Native/model/browser tests still require their
engines, models or browser executables; missing optional runtime coverage is stated
explicitly. Local test success does not stand in for Windows/classroom endurance
acceptance. Hosted validation can resume when allowance is available. Draft work
can continue without purchasing Actions minutes or changing the product's free,
local inference requirements.

Typical local checks from the project root:

```bash
python -m pytest -q
ruff check .
node --test tests/js/live_caption_recovery.cjs
git diff --check
```

Use `RUN_BROWSER_TESTS=1` only with the required installed Chromium and dependencies;
this switch enables tests, it does not install or substitute a browser.
