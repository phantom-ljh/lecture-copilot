# Optional DeepSeek-backed translation - M7L

Local CTranslate2/Marian translation remains the default. The service can instead
use a DeepSeek-compatible chat-completions endpoint when the operator explicitly
opts in. Until then, no transcript text is sent to any external translation service.

## Opt-in configuration

Set these environment variables (or `.env` entries through the existing
`LECTURE_COPILOT_` prefix):

| Variable | Meaning |
| --- | --- |
| `LECTURE_COPILOT_TRANSLATION_ENGINE=deepseek` | Select the remote provider instead of local Marian. |
| `LECTURE_COPILOT_DEEPSEEK_API_KEY` | Required bearer token. Never committed. |
| `LECTURE_COPILOT_DEEPSEEK_BASE_URL` | Optional; defaults to `https://api.deepseek.com`. |
| `LECTURE_COPILOT_DEEPSEEK_MODEL` | Optional; defaults to `deepseek-chat`. |

`LECTURE_COPILOT_TRANSLATION_TIMEOUT_SECONDS` still bounds each worker call. The API
key is inherited into the isolated worker process through the environment; it is
not written to the temporary manifest, response, or logs. Error responses contain
only fixed, generic labels.

## Behavior and privacy

Selecting this engine sends each requested source text to the configured external
endpoint for English-to-Simplified-Chinese translation. Operators are responsible
for the data-retention and privacy implications of that external service. Raw ASR
text is never changed; translation remains separate evidence, and the original
transcript stays immutable.

The request/response contract is unchanged. Results use
`engine: "deepseek-api"`, `model_name` from configuration, and no local
`model_sha256`/`tokenizer_sha256` fields. Source text, its SHA-256, translation,
and chunk reconstruction are validated exactly as for local results. A single
chunk is emitted per request; the source-chunk length limit is widened for this
provider because the remote model receives the complete text in one call.

## Isolation and failures

Every call runs in a fresh subprocess, with bounded timeout, suppressed
stdout/stderr, and temporary manifest/result files. The worker maps missing key,
timeout, and provider failure to `unavailable`, `timeout`, and `failed`, which the
service converts to 503, 504, and 502 respectively. No partial translation is
returned; source mismatch, malformed JSON, and empty remote output fail closed.

## Verification

Deterministic tests cover remote/local fingerprint contracts, exact request
payload and authorization header, HTTP/malformed/empty/timeout error mapping,
worker isolation, temporary-file cleanup, service selection, and opt-in
availability. Tests use a fake response and make no network calls.

Real translation quality, professional-term accuracy, latency, and the external
provider's privacy posture still require separate, representative evaluation.
