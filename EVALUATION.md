# Evaluation in CCA-Lab

Evaluations support repeated seeds, grouped mean/SD tables, error-bar charts and explicitly scored fallback labels. [REPETITIONS.md](REPETITIONS.md) defines the updated scoring and repetition conventions.

## Workflow

Composite tasks have per-member target/gold mappings and independent/combined
execution variants. Their reports offer overall all-task exact match and original
metrics for each member. See [COMPOSITES.md](COMPOSITES.md) for setup, dependency
instructions, scoring, and the optional `member=KEY` report/chart parameter.

1. Open **Gold datasets → Upload CSV** and wait for import.
2. Choose **Map columns**. Map document ID, text, gold label and optional context; defaults are `doc_id`, `text`, `gold_label`.
3. Select single-label or multi-label mode. Multi-label cells split on a literal separator, default `|`. Empty gold cells for nonempty targets require explicit permission in multi-label mode. Empty target/context cells are accepted and produce warnings; task policies define empty-target outcomes. Document IDs must be unique and nonempty after trimming. Labels are case-sensitive; empty components and duplicates are invalid.
4. Open **Evaluations → New evaluation**, select the task first, then select its gold registration. A composite can use a composite registration or map existing ordinary registrations to its members.
5. Choose connection, models, parameter values and Off/On/Compare both switches. **Generate configurations** creates the Cartesian product; review each configuration. Repeat with other connections if needed.
6. Choose seeds, joint/binary strategy, batch size, context, output fields and execution settings in the same configuration builder. Inspect the query estimate and actual-data prompt preview. See EXPERIMENTS.md.
7. Start the evaluation. Each configuration becomes a persistent job; variants sharing a server run sequentially with their configured request concurrency; different servers can run simultaneously.
8. Choose **Compare** to inspect quality, runtime, class metrics, confusion matrices, predictions and downloads. Pause/resume/cancel applies to eligible child runs. Each child also has an individual result view.

Gold/task modes and label cardinalities are validated before any jobs are created. Single-label tasks require exactly one category ID. Multi-label tasks accept an empty set when no category applies; enable empty cells in the gold registration to use blank gold assignments. Gold labels are not added to prompts. Keep manually authored few-shot examples separate from evaluation examples to avoid leakage.

A separate read-only check validates every registered gold row when the task or
gold selection changes in Step 3. Start remains disabled while validation is
pending or failed; a retry button is available if the check fails. This check
makes no model calls and creates no registrations or jobs. Start repeats the
checks transactionally. A prompt preview shows how inputs and codebooks compile;
its existence alone does not establish that gold annotations are valid. A
`Gold-Row` error is raised before model execution. The error identifies unknown versus duplicate
IDs, the document ID, gold column, raw cell, separator, expected category IDs and
pinned task revision. Use category IDs, not display names. For example, `R11|R21`
requires separator `|`; the literal string `[]` is not a blank CSV cell and is not
automatically interpreted as an empty label array. Changing a separator requires
saving the gold registration again so its stored labels are reparsed.

For unavailable targets, set the ordinary task's empty-target policy to **Not
applicable** to exclude them from scoring. In a composite, select **Use latest
revision** for that member and save the composite after editing the ordinary
task. Merely changing its library definition does not update a pinned member.
When an invalid ID is present in another composite member's codebook, the error
names that member as a mapping clue. For example, `reaction` reading `U15` from
`User request: codes` means its registered gold column must be checked; changing
the CSV or the reaction codebook to accept a request code is not an appropriate
repair. Edit the selected composite gold registration, map the reaction target
and gold columns, save, then select the saved registration in Step 3.
For an empty target, blank gold records no labels, and `NA`/`N/A` records unavailable
gold outside the category vocabulary. A local N/A task outcome skips category
validation/scoring for that unavailable target. Independent execution previews
one member; choose **Combined** to request all available members in one prompt.

Gold registrations preserve normalized labels and column mappings. Use Edit to change the name, source dataset, column mappings, label mode, separator or empty-cell policy. Unused registrations update in place; registrations referenced by evaluations are saved as new revisions, leaving existing evaluations and their gold data unchanged. Invalid edits roll back atomically. Default maximum: 50,000 gold rows (`CCA_LAB_MAX_EVAL_ROWS`) and 50 base configurations and 500 expanded runs per evaluation. Metric computation retains gold/prediction labels in memory, so increasing these limits increases memory requirements.

## Quality metrics

Two scoring scopes are available:

| Scope | Documents scored |
|---|---|
| Common valid documents (default) | Identical intersection of assigned predictions from completed, non-cancelled runs |
| Valid documents per variant | Each variant's own assigned subset (including fallbacks), which may differ in difficulty |

Coverage uses applicable gold documents: N/A targets are excluded from its denominator. Overall composite scoring uses applicable members and excludes items with no applicable members. Accuracy (all) scores fallback labels as assigned output; unassigned or unprocessed applicable records count as incorrect. Failed multi-label predictions are not treated as empty label sets.

| Metric | Single-label | Multi-label |
|---|---|---|
| Accuracy | Correct class fraction | Exact-match/subset accuracy |
| Precision, recall, F1 | Per class; macro, micro, weighted | Same, plus sample average |
| Cohen's kappa | Multiclass and binary per class | Binary per class; macro mean of defined class kappas |
| Matthews coefficient | Multiclass and binary per class | Binary per class; macro mean |
| Hamming loss | Class error fraction | Fraction of incorrect label indicators |
| Jaccard | Where included in report | Sample-average label-set similarity |

Macro includes every task class, including classes without gold support. Weighted uses gold support in the selected subset. Micro pools TP/FP/FN. Precision/recall/F1 with a zero denominator are 0; undefined kappa is null; zero-denominator MCC is 0, following scikit-learn. No valid documents yields null/n/a metrics. Multi-label macro kappa/MCC are not global multiclass coefficients.

Rationale, evidence and thinking are not scored for semantic quality. Validation failures in requested output fields invalidate the entire response and therefore affect coverage.

## Runtime comparison

Quality and runtime appear together in the report, model comparison tables and chart metric selector. Runtime always covers the whole variant, independent of scoring scope.

| Field | Meaning |
|---|---|
| `active_seconds` | Sum of timed processing batches, including retries and client overhead, excluding pauses and waiting between batches |
| `elapsed_seconds` | First start to finish, including pauses |
| `documents_per_second` | Processed records / active seconds |
| `successful_documents_per_second` | Valid records / active seconds |
| `mean_document_seconds` | Allocated request duration including retries / processed records |
| `completion_tokens_per_second` | Reported output tokens / active seconds; unavailable token counts contribute 0 |
| `timing_complete` | Whether the full active measurement is available |

Per-document times allocate shared batch duration equally; they overlap with parallel requests and must not be summed as job wall time. No-work rates appear as n/a. Uncleanly interrupted timing cannot provide reliable active/elapsed comparisons. Model startup, caching, API network overhead, context lengths, output budgets and concurrency can affect timings. CCA-Lab reports observed application runtime, not isolated GPU inference time.

## Saved outputs and reports

After all variants finish or cancellation drains, the worker saves reports for both scoring scopes. Failed report generation can be retried. Reports support JSON, metrics CSV, per-class CSV, standalone HTML and ZIP. The ZIP includes quality and active-runtime charts, class charts, per-variant confusion matrices and gold/prediction CSV. Charts can also be downloaded individually as SVG or PNG.

The UI exposes macro/micro/weighted/sample quality summaries, per-class tables, confusion views and a paginated prediction viewer. Class charts show up to 40 classes; tables and CSV contain all classes. Gold/prediction exports include unprocessed rows and are available as CSV/JSONL. CSV formula escaping is applied; JSONL retains raw strings.

Prediction rows retain rationale, validated evidence with character offsets, returned thinking, raw response, attempts, errors and timings. Thinking returned on retries remains in `attempt_outputs`; hidden server-internal reasoning is not accessible. See README for task thinking controls and provider mapping.

## API

| Endpoint | Purpose |
|---|---|
| `POST /api/gold-sets` | Register imported dataset with column mapping |
| `GET /api/gold-sets[/{id}/preview]` | List / preview normalized gold records |
| `POST /api/evaluations` | Start task + gold dataset + variant configurations |
| `GET /api/evaluations[/{id}]` | Progress, snapshots and runtime |
| `POST /api/evaluations/{id}/{pause,resume,cancel}` | Control eligible variants |
| `POST /api/evaluations/{id}/retry-report` | Retry failed report calculation |
| `GET /api/evaluations/{id}/report` | `scope=common|valid`, `format=json|csv|class_csv|html|zip` |
| `GET /api/evaluations/{id}/chart` | `kind=overview|classes|confusion`, `metric`, `scope`, `job_id`, `format=svg|png` |
| `GET /api/evaluations/{id}/predictions` | Paginated variant predictions |
| `GET /api/evaluations/{id}/export-predictions` | CSV/JSONL over all variants |
| `DELETE /api/evaluations/{id}` | Delete completed evaluation and its child runs/results |
| `DELETE /api/gold-sets/{id}?cascade=true` | Delete registration and dependent completed evaluations |
| `POST /api/predictions` | Run one dataset through `task_ids` using the selected model/query |
| `GET /api/predictions[/{id}]` | Prediction batch status, runs, runtime and saved files |
| `POST /api/predictions/{id}/{pause,resume,cancel,retry-export}` | Control batch / retry failed export |
| `GET /api/predictions/{id}/download/{format}` | Persistent CSV/JSON/JSONL/Parquet/manifest |
| `DELETE /api/predictions/{id}` | Delete completed batch, child runs and files |

Interactive request schemas are at `/docs`. There is no automatic hyperparameter optimization, cross-validation or confidence interval estimation. Add seeds as explicit variants for repeated runs.

Single-run configurations display metric values without standard deviations or error bars. Repeated configurations retain means and sample SD. Raw report JSON retains the aggregate statistics.

PUT /api/gold-sets/{id} accepts the same fields as registration and returns {id, revised_from}. A revised_from value indicates that a new registration was saved to preserve prior evaluations.

Metric tables in the workspace and self-contained HTML reports support column sorting. Select a header to sort ascending, then again to sort descending; keyboard Enter/Space is supported. Means sort by their numeric value, unavailable values remain last, and sorting does not change stored results or exports.
