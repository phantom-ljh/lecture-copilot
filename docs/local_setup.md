# Local setup and configuration checks

The project reuses Docling for document conversion, faster-whisper for recognition,
CTranslate2/SentencePiece for English-to-Chinese translation, and an independently
run local chat server for summaries. Start with the features you actually need.
The course-context, raw-source receipts, privacy, citations and recovery contracts
remain in Lecture Copilot. See [open-source reuse](open_source_reuse.md).

## Install and start

Use Python 3.11–3.13. From the checked-out repository, on Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[ingestion,asr,translation,models]"
python -m lecture_copilot.doctor
python -m lecture_copilot
```

On Linux/macOS:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[ingestion,asr,translation,models]'
python -m lecture_copilot.doctor
python -m lecture_copilot
```

These installs use the existing optional dependency groups. `.[ingestion]` suffices
for course preparation; add `asr` for recognition and `translation` for translation.
Install FFmpeg separately and put its executable on PATH before starting the app.
The browser microphone requires a secure context such as localhost.
Open `http://127.0.0.1:8000/`; click **检查本地配置** to inspect feature requirements.
The check is explicit, read-only and does not install anything or contact a model server.

## One-command local startup

For the first representative Windows model/microphone test, follow
[the short pilot guide](windows_pilot.md). `python -m lecture_copilot.doctor --profile
local.json` checks the same explicit profile without loading models or creating storage.
`python -m lecture_copilot.runtime_probe --profile local.json --feature translation`
explicitly makes one bounded local translation call; `--check-only` performs presence
checks instead. Add `--feature summary` only after starting your loopback chat service.
ASR requires `--feature asr --audio sample.wav`, an explicitly supplied 0–30 second
mono 16 kHz PCM16 WAV no larger than 1 MiB. Input is bounded and validated before any
selected inference. No microphone is opened, model downloaded or classroom database
created. Repeated feature flags are deduplicated; unselected features are not called.

The probe reuses production isolated services with configured worker timeouts. ASR
decoding has its existing additional 30-second deadline. Independent failures do not
skip later selected stages; Ctrl+C stops the run. Translation/summary use a built-in
synthetic revenue/negation example, not your ASR result or a classroom chain. Its JSON
report includes stage status, issue codes, service wall time, output-unit counts and
OS/Python/architecture, omitting paths, route names and all original/generated text.
No files are saved by the probe beyond service-owned temporary files that are removed
on completion. Exit 0 means all selected checks/calls completed, 1 means a selected
stage was blocked/failed/timed out, 2 means startup/input failure, and 130 means handled
interruption. Even a completed empty ASR result does not certify useful recognition.
Quality, microphone and live-pipeline acceptance flags remain false. Service timing
includes construction/lazy model loading and is not provider inference time or live latency.

### Save an explicit local profile

After explicitly installing your selected free models, save their local paths once:

```powershell
python -m lecture_copilot.profile --output 'C:\LectureCopilot\local.json' --asr-model 'C:\models\whisper-small' --translation-model 'C:\models\opus-mt-en-zh' --data-dir 'C:\LectureCopilot\data'
python -m lecture_copilot --profile 'C:\LectureCopilot\local.json' --check-only --require asr --require translation
python -m lecture_copilot --profile 'C:\LectureCopilot\local.json'
```

Replace example paths with your actual model and data directories. For existing data,
select its original directory; no migration/copy occurs. The same arguments work on
Linux/macOS with local paths. Model files/native packages can still be missing or
incompatible; creation only saves configuration and performs no inference/check/download.
There is no new optional dependency or required paid service.

Optional local summaries add **both** `--summary-endpoint
http://127.0.0.1:8080/v1/chat/completions` and `--summary-model lecture-local` to
the creation command; start your local llama.cpp server separately as documented below.
The profile reuses the existing loopback-only HTTP validator. Credentials, URL queries,
remote endpoints and unknown fields such as API keys are rejected. No account data is
stored. Profiles contain private local paths/route labels; keep the file private.

The generator requires a new file and never overwrites an existing file or symlink.
It stores UTF-8 JSON, requests mode 0600 for new files and 0700 for new directories
on POSIX, and cleans up a failed new write. Windows permissions depend on its ACLs.
It does not change `.env`, shell environment variables, models or databases. A failed
existing-file creation returns 1; other invalid/unwritable output returns 2.

Profiles are loaded only when `--profile` is supplied; no automatic file search occurs.
Reading is bounded to 16 KiB. Duplicate keys, bad version/types, unknown fields,
malformed/oversized data and incomplete summary pairs fail before server/storage setup,
with redacted diagnostics. The generator saves absolute paths. If manually using relative
paths, they resolve against the resolved profile file's directory, not the launch cwd.

Precedence: explicit `--data-dir` overrides profile `data_dir`; a profile data directory
overrides both existing database settings. Other provided profile fields override effective
environment/`.env` model settings. Omitted fields preserve existing settings. Explicit
JSON `null` disables ASR/translation paths; set both summary fields to null to disable
summary configuration. `data_dir` cannot be null. Base environment settings must still
be valid. The supported profile fields are `schema_version` ("1"), `asr_model_path`,
`translation_model_path`, `data_dir`, `summary_endpoint`, and `summary_model_name`.
No port, host, credential or arbitrary application setting is accepted.

Three-platform installed-wheel CI now creates a profile with the installed module,
checks it without creating data, and reuses it to restart/reopen course and PCM evidence
from different working directories. This tests profile/packaging behavior, not model quality.

`python -m lecture_copilot` and the installed `lecture-copilot` command start the
same existing workspace on **127.0.0.1:8000 only**. Open the printed URL after the
server reports startup complete; press Ctrl+C in the terminal to stop. No browser
is opened automatically. The launcher reuses Uvicorn and the existing setup checker,
without new dependencies, model downloads, cloud calls or an external summary process.
Missing optional model features do not prevent course/history review; their existing
workspace controls still show the requirements.

By default, new databases use `LectureCopilot` under the current user's home folder,
so changing the terminal working directory does not create another empty workspace.
Each separately configured `LECTURE_COPILOT_COURSE_DATABASE_PATH` or
`LECTURE_COPILOT_SESSION_DATABASE_PATH` (including `.env` settings) remains effective.
**`--data-dir` explicitly overrides both database paths**, for this run only.
The launcher prints both effective absolute database paths. This affects saved course
packs, classroom audio/receipts and completed archives; downloaded model directories
remain separately configured and unchanged. It does not save environment settings.
Continue using the same environment or `.env` when launching from another directory;
relative configured model/database paths still resolve against that working directory.

For an existing checkout previously run with Uvicorn's `storage/` defaults, keep its
data by passing the **absolute path to that existing folder**. There is no automatic
migration, copy, overwrite or deletion. For example:

```powershell
python -m lecture_copilot --data-dir 'C:\projects\lecture-copilot\storage'
python -m lecture_copilot --check-only --require asr --require translation
# If port 8000 is occupied, choose another explicitly:
python -m lecture_copilot --port 8001
```

Linux/macOS example: `python -m lecture_copilot --data-dir /home/me/lecture-copilot/storage`.
The path is your actual data directory, not a mandatory example location. The direct
development command remains available:
`python -m uvicorn lecture_copilot.main:app --host 127.0.0.1 --port 8000`; its original
settings/relative storage behavior is unchanged.

`--check-only` displays configuration presence and effective paths without creating
directories, opening database files, binding a socket or loading the application/native
engines. `--require` can repeat `ingestion`, `asr`, `translation`, or `summary`; a missing
selected feature returns 1 before starting or creating storage. Checks still establish
only configuration presence, never native compatibility, lecture accuracy or latency.
Invalid settings/storage return 2. An occupied/unavailable port returns 1 without a
silent alternative port or a new data directory. Startup reserves the loopback socket
before testing directory writability; it does not alter existing database bytes. New
directories request mode 0700 on POSIX; Windows access remains governed by Windows
permissions. The existing repositories retain their database privacy/transaction rules.
Only one application worker is used; proxy headers and HTTP access logging are disabled.

A real subprocess test verifies local health/workspace startup, course and PCM audio
persistence across working directories, and graceful SIGINT shutdown on Linux. Windows
and macOS installer/device acceptance remain pending; no native model was run for this
launcher milestone.

## Installed package regression

CI now has separate Ubuntu, Windows and macOS installed-runtime jobs. Each builds a
wheel, installs it with only core dependencies into a fresh virtual environment, runs
`pip check`, then executes `tests/installed_runtime_smoke.py` outside the checkout.
The check rejects editable/source imports or missing installed console entry points.
It verifies the offline doctor/catalogue, check-only without creating storage, the
workspace and every HTML-linked local asset plus the recording worklet, local health,
course/PCM persistence across two working directories and verified original audio
after restart. Temporary data/working paths include spaces and Chinese characters.

Shutdown is checked against Uvicorn's completed application lifecycle, with SIGINT
on POSIX and CTRL_BREAK_EVENT in a dedicated Windows process group. The Windows
launcher now normalizes orderly signal shutdown to exit 130, including Windows
SIGBREAK replay; every platform still requires completed cleanup and a closed listener.
The installed interpreter path retains virtual-environment symlinks. No browser,
microphone, FFmpeg execution, model download or native inference is exercised.
Core installation checks are separate from full optional-package/native-model,
real-device microphone, Windows manual installation and classroom acceptance.

To reproduce after building/installing a wheel into a fresh environment:

```powershell
# From the checkout; the test itself runs outside it.
python tests/installed_runtime_smoke.py --python 'C:\test-env\Scripts\python.exe'
```

On Linux/macOS select `/absolute/path/to/test-env/bin/python`. Use the venv interpreter
path, not its resolved base-Python target. The smoke uses a disposable data directory
and does not read or migrate your real course/classroom databases.

## Recognition and translation models

The default product is free: no paid API credits, subscription, license key,
cloud inference or purchased GPU is required. Recognition/translation use CPU
inference; summaries use a separately run local CPU-capable server. Your existing
computer needs enough memory/disk space; downloading public packages/weights needs
internet access. Software and model fees are not part of this path.

Use the optional `.[models]` downloader (Apache-2.0 Hugging Face Hub SDK), not a
hosted inference endpoint. Inspect the catalogue offline, then explicitly download
only the features you need into **new** directories:

```bash
python -m lecture_copilot.free_models list
python -m lecture_copilot.free_models install asr --directory storage/models/whisper-small
python -m lecture_copilot.free_models install translation --directory storage/models/opus-mt-en-zh
# Optional: only if you want local summaries
python -m lecture_copilot.free_models install summary --directory storage/models/qwen-summary
```

`lecture-copilot-models` is the equivalent installed console command. See the
[pinned free model catalogue](free_models.md) for licenses, revisions and limits.
Downloads are anonymous (`token=False`), use the explicit public Hub endpoint,
disable SDK telemetry, preserve model cards/license files and generate
`lecture-model.json` with file sizes/SHA256. Translation weights additionally match
the previously checked expected SHA256. ASR/summary hashes are acquisition receipts,
not independently pinned expected hashes or proof of native compatibility.
Existing directories are never overwritten. Failed downloads, unresolved LFS
pointers, empty/missing files or failed publication clean up temporary files; no
paid fallback, automatic login or automatic configuration change occurs. If public
access becomes unavailable, installation fails. Download retries require a new
explicit command; this tool does not promise cross-command partial-download resume.

Set `LECTURE_COPILOT_ASR_MODEL_PATH` to the installed Whisper directory and
`LECTURE_COPILOT_TRANSLATION_MODEL_PATH` to the installed Marian directory using
the absolute paths printed after success. The application never downloads models
at startup or during lecture processing. The existing provider contracts are in
[transcription](transcription_contract.md) and [translation](translation_contract.md).

PowerShell example (replace the paths with your actual directories):

```powershell
$env:LECTURE_COPILOT_ASR_MODEL_PATH = 'C:\models\whisper-small'
$env:LECTURE_COPILOT_TRANSLATION_MODEL_PATH = 'C:\models\opus-mt-en-zh'
python -m lecture_copilot.doctor --require asr --require translation
```

The check reports required filenames but never outputs configured private paths,
model route names or endpoint credentials. Files merely being present does not
prove weights, tokenizers, native packages or language support are compatible.
The existing inference workers still validate and fail safely when loading or decoding.

## Reuse llama.cpp for local summaries

Optional: obtain `llama-server` from the [upstream project](https://github.com/ggml-org/llama.cpp).
The optional catalogue supplies Qwen2.5-1.5B-Instruct Q4_K_M, with Apache-2.0
weights. This is an installation candidate, not a validated lecture-summary model.
Use its installed file with the existing local adapter:

```bash
llama-server -m /absolute/path/to/qwen-summary/qwen2.5-1.5b-instruct-q4_k_m.gguf --host 127.0.0.1 --port 8080 --alias lecture-local -c 32768
```

On Windows use `llama-server.exe` and your actual Windows model path.
The context size is an example, not a guarantee of model support or available memory.
A summary may contain up to 24,000 source characters plus instructions and output;
choose supported context and test the representative worst case. No specific model
quality or throughput is asserted by this setup example.

Configure the app, then restart it:

```powershell
$env:LECTURE_COPILOT_SUMMARY_ENDPOINT = 'http://127.0.0.1:8080/v1/chat/completions'
$env:LECTURE_COPILOT_SUMMARY_MODEL_NAME = 'lecture-local'
python -m lecture_copilot.doctor --require summary
```

Linux/macOS use `export NAME=value` for the same environment variables.
The route name corresponds to the server alias. The adapter uses its documented
chat/JSON interface; existing source and citation checks still apply. Optional
manual `GET http://127.0.0.1:8080/health` inspects llama.cpp server status. A successful
health response is not evidence of summary quality or chat-schema compatibility.
The doctor does not perform that request. The app accepts only local HTTP loopback
chat routes, does not forward credentials, and does not start the external server.

Upstream reference: [server arguments and APIs](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md).
A native llama.cpp model has not been run for this milestone; transport/citation
contracts are verified with synthetic providers.

## CLI and report contract

```bash
python -m lecture_copilot.doctor --json
python -m lecture_copilot.doctor --require ingestion --require asr
lecture-copilot-doctor --json --require translation
```

The installed console command and module command are equivalent. Without `--require`
the command only reports, exit 0. With one or more required features it returns 1
if any selected feature fails configuration checks; unselected optional features
do not affect the exit status. Invalid settings return 2 with redacted diagnostics.
`GET /ui/setup` returns the same four-component report, with `Cache-Control: no-store`.
Report version 1 explicitly says `configuration_presence_only`,
`inference_tested=false` and `server_contacted=false`.

Checks discover package names without importing optional engines and inspect fixed
model filenames and FFmpeg PATH presence. They do not read model weights, execute
FFmpeg, query model servers, access courses/audio/database files, download weights,
verify native libraries, or evaluate accuracy/endurance. After changing environment
variables or `.env`, restart the app; checks use its effective settings.
