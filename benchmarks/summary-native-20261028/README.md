# Native CPU summary diagnostics, 2026-10-28

Synthetic authored text, not recorded classroom speech or independent human grading.
Baseline uses production source at 5e7848fe7d01aefd4815bebb5b5fee5d3deae294;
new diagnostic harness retains each start/end event and bounded raw HTTP response.
Qwen2.5-1.5B-Instruct Q4_K_M, pinned revision and hash from acquisition.json;
llama-cpp-python 0.3.36 CPU wheel, 2 threads, context 8192, 45-second call budget.

Baseline: all 8 attempted; 5 accepted, 3 rejected; no unfinished/unattempted calls.
Accepted means structural/minimum-language/known-confusion checks only.
Observed defects include spring translated as 春天, Monday changed to 一月一号,
and missing uncertainty/limitations. Discount-rate confusion and two English-only
responses were rejected. No semantic accuracy percentage or release promotion.

Start events preserve full source and request/input hashes. Raw files include
rejected responses; finished events distinguish accepted outputs and failures.
Interruption reporting preserves unfinished and unattempted denominators.
