# Context capacity and runtime diagnostics

Evaluation, prediction and standalone jobs share the same capacity controls and
diagnostics. Codebooks, examples, input, model thinking and the answer all need
capacity; limiting target-text characters does not limit the complete prompt.

## Model context window

**Model context window (tokens)** accepts a number, comma-separated numbers, or
`default` (blank also means server default). It is independent of **Maximum output
tokens**. Each context value creates an experiment variant and is retained in
immutable snapshots, seed grouping, configuration reuse and report metadata.
New configurations default to **32768** tokens. Existing saved configurations and
job snapshots retain their recorded settings; regenerate configurations and start
a new run to change them.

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

## Empty targets and context

Blank, whitespace-only and null target/context cells are warnings. In the ordinary
task editor, **When target text is empty** selects one of three local outcomes:

- **No labels (`[]`)**, the default, including the explicit empty-target exception
  for single-label instruments.
- **Not applicable**, with `status: not_applicable` and null labels. N/A is outside
  the codebook vocabulary and is excluded from scoring and coverage denominators.
- **Assign a category**, selecting an existing category ID. This is an intentional
  task policy assignment, not a failed model response or execution fallback.

These settings are stored as CCA-Lab task metadata (`empty_text`), pinned with the
task revision, and included in task JSON and job snapshots. Standard CCA exports
contain the unchanged codebook. To update a composite, save the ordinary task,
select **Use latest revision** for that member and save the composite.

Empty targets consume no API attempts, retries or model confidence. Available
members still run, including combined prompts with incomplete tuples. Combined
responses request only nonempty members; local outcomes are merged into the saved
task results. Fixed empty-target decisions are supplied in the prompt so that
documented label dependencies can still use them; the model cannot override them.
All-empty items need no API call. Empty mapped context means no
context is available. Invalid column selections and overlong-input limits remain
configuration/input errors.

Gold registration accepts incomplete tuples. For an empty target, a blank gold
cell records no labels, and `NA`/`N/A` records unavailable gold, which requires the
task's N/A policy when evaluating. Nonempty target gold validation is unchanged.
Overall composite scoring uses the applicable members; items with no applicable
members are excluded. Reports expose applicable, N/A and policy-assignment counts.

Evidence still has to resolve to a span of the respective target. Common quote
escaping, apostrophe, dash and whitespace changes can be aligned only when the
normalized match is unique. Saved evidence contains the exact source quote and
offsets, retains the original generated quote, and raises a visible normalization
warning. Paraphrases, ambiguous matches and quotes from sibling targets remain
validation errors; the run warning names the member and concrete validation issue.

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
