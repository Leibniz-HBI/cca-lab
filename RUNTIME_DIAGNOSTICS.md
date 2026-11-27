# Context capacity and runtime diagnostics

Evaluation, prediction and standalone jobs share the same capacity controls and
diagnostics. Codebooks, examples, input, model thinking and the answer all need
capacity; limiting target-text characters does not limit the complete prompt.

## Model context window

**Model context window (tokens)** accepts a number, comma-separated numbers, or
`default` (blank also means server default). It is independent of **Maximum output
tokens**. Each context value creates an experiment variant and is retained in
immutable snapshots, seed grouping, configuration reuse and report metadata.

- Ollama receives the configured value as `options.num_ctx`; the output allowance
  remains `options.num_predict`.
- OpenAI-compatible connections use the value for planning, runtime diagnostics
  and bounded output retries. No unsupported context parameter is sent. Configure
  the actual context allocation on the server.
- The output allowance must be smaller than the context window. Contradictory
  selections display an immediate error and are rejected by the API before jobs
  are created.
- Larger contexts require more model-server memory. The setting does not verify
  hardware capacity or override a provider's unsupported model limits.

For the Grok composite failure pattern, begin with context `32768`, output `8192`,
few-shot examples `0`, batch size `1`, and low concurrency for a small diagnostic
run. Inspect the actual token usage and allocated server context before scaling
up. A per-category example limit of `1` can still select dozens of examples across
several codebooks. Use equivalent context settings when comparing execution modes.

## Checks before starting

After generating configurations or changing dataset mappings, the form compiles
sample requests through the worker's compiler without calling a model. Start waits
for this local sample check to finish. Capacity warnings do not require a separate
approval and do not silently remove configurations or examples.

Warnings identify large prompts with unspecified context, estimated overflow,
little remaining capacity, and large numbers of reference examples. The estimate
uses UTF-8 bytes / 4 with message and schema allowance. It is explicitly approximate,
not a model-specific tokenizer count, and never rejects a request on its own.
Provider templates, reasoning and later/longer records may require more capacity.

The check uses sampled dataset rows and inspects up to 100 member/category request
types per configuration/task combination, and up to 100 combinations in the UI.
Any sampling limits or unavailable checks are displayed. A failed sample check
does not prevent processing other valid rows. Prompt previews include the same
diagnostics. API clients can call `POST /api/experiments/preflight` with the same
payload as `/api/experiments/preview`; it returns compact diagnostics and no model
request/response. No model inference or credential headers are involved.

## Length stops and retries

A server's `length` stop alone does not identify which limit was reached:

- Reported generation at the requested output allowance is positive evidence of
  output exhaustion. Unresolved results can retry with a doubled allowance,
  capped at the configured context minus reported prompt usage. The original
  snapshot remains unchanged; actual budgets are recorded in each request.
- A stop at the configured total context capacity, or far below the requested
  output allowance despite reported usage, indicates a context/server limit.
  The diagnostic explains the measured prompt/generation counts and the remedies.
  It does not blindly increase the output allowance.
- Missing token usage, or thinking without an answer and useful stop metadata,
  leaves the cause uncertain. The warning says so; output is not increased based
  solely on this ambiguity. Ordinary bounded retries remain available.
- A complete, valid answer is retained even at a length stop, with its capacity
  warning. Invalid items retain their ordinary retry/validation behavior.

## Protective pauses

If unresolved results encounter a context/server capacity limit, memory exhaustion,
an authentication failure, a missing model/endpoint, an oversized request, or a
rejected structured-output format or thinking control, the affected job requests a protective pause
when more work remains. No new requests are sent after the pause is observed;
in-flight calls drain. Other experiment jobs can continue.

Accepted results and charged attempts survive the pause/restart. Existing retry
limits and permanent HTTP-error semantics remain in force. If the server
configuration was corrected without changing the experiment, resume can continue
eligible pending decisions. For changed task/query settings, or to rerun terminal
failures, create a new run. Settings and failed rows are never silently rewritten.
Cancel unresolved runs if you want to finalize partial evaluation reports or
prediction exports without resuming them.
When all work is already terminal, the run finishes with errors and warnings
instead of pausing an otherwise finished job.

## Monitoring and saved artifacts

Job, evaluation and prediction details show actionable warnings from the latest
100 request records. Repeated equal total-token ceilings are highlighted, as are
recent requests without valid classifications and high failure/fallback rates.
Warnings can coexist with successfully recovered results and are not accuracy
estimates. Historical length-stop logs are reinterpreted for display without
changing their saved responses.

Request logs retain prompt statistics, warning codes, stop reasons, token usage,
output/context-limit classification and protective-pause metadata. Evaluation
report JSON/HTML and prediction manifests preserve diagnostics. Metrics CSV adds
the configured `context_window`. No database schema migration is needed.

Ollama references: [runtime parameters](https://docs.ollama.com/modelfile),
[context allocation and memory](https://docs.ollama.com/context-length).

## Verification

The Python suite includes the exact 8,165-prompt + 27-generated failure pattern,
bounded output growth, both workflow pause/resume paths, historical log diagnosis,
and concurrent calls draining into a finished run.

For the optional browser regression, start `python tests/diagnostics_server.py` in
a Linux/WSL environment with the project installed, then run
`node tests/diagnostics_browser.cjs` with Playwright available. The fixture uses
temporary data and a fake Ollama endpoint; it never calls a real model. Set
`CCA_LAB_BROWSER_CHANNEL=chrome` if using an installed Chrome rather than a
Playwright browser download. Stop the fixture process after the check.
