# Composite classification tasks

A composite groups 1–50 named members. Each member pins an ordinary CCA codebook
revision; a codebook can be reused under different member keys. Members can mix
single-label and multi-label classification and can target the same or different
CSV columns. Nested composites are not supported.

## Define and map

1. Create the ordinary codebooks under **Define tasks**.
2. Choose **New composite task**, name its members, and select their codebooks.
3. Edit **Composite instructions / meta prompt** if dependencies exist between
   input fields, data items, or task decisions. The default explicitly assumes no
   specific dependency. The editor displays this guidance permanently and reminds
   you while the default remains unchanged. Explain which texts belong together,
   which context each task may use, and how their decisions relate. Related texts
   must be columns of the same CSV row: separate rows are independent items.
4. Register gold annotations in **Prepare data**. You can register ordinary gold
   datasets for individual column pairs, or choose **Register composite gold** to
   map all members together. Both use one shared CSV and document-ID column.
5. In **Evaluate & refine**, select the **Classification task** first. For a
   composite, **Gold mapping source** offers two paths:
   - **Map existing gold registrations to members**: choose an ordinary gold
     registration for every named member. Review the displayed text, annotation
     and context columns. A combined gold registration is created atomically
     when the evaluation starts; the original registrations are preserved.
   - **Use a composite gold registration**: select an existing registration with
     matching member keys and classification modes. Its target, gold and context
     columns are displayed for every member before starting.

The composite gold editor preserves unsaved mappings, separators and empty-gold
choices per CSV while switching datasets or composite definitions. Matching
member names keep their choices. When a target/gold column has no exact default
match, explicitly select it; the editor never silently selects the first column.
After saving, the editor waits for the saved workspace settings to load before
closing, so immediately reopening a task or registration uses the saved revision.

All member registrations must use the same imported CSV and document-ID column;
different CSV files are not joined automatically. Incompatible selections display
an immediate error and disable Start. The server verifies row and document-ID
alignment, label modes, category IDs and gold-column isolation before enqueuing
any jobs. Separators and empty-gold policies are preserved per member. Gold
columns cannot be used as any member's text or context. Source registration IDs
and mappings are retained in evaluation and job snapshots; editing a used source
creates a revised registration. Prediction needs member text/context mappings
but no gold labels.
Step 3 checks the entire registered gold selection without model calls as soon as
it is selected. Errors identify the member, row, column, rejected IDs and pinned
codebook revision. N/A decisions for unavailable targets are excluded according
to each member's policy, so missing posts do not produce false label mismatches.

Revisions embedded in a composite do not follow later library edits or deletions.
Use **Use latest revision** to deliberately update a member before saving the
next composite revision. Native CCA-Lab task JSON preserves the full composite;
CCA export remains an operation on the constituent ordinary codebooks.

## Compare execution methods

The shared experiment builder adds **Task execution** with Independent, Combined,
and Compare both. This is separate from **Classification strategy**, which chooses
full-codebook versus per-category binary classification within each member.

| Configuration | Input to each request | Decisions |
|---|---|---|
| Independent, context off | Member's target text | One member |
| Independent, context on | Member's target plus other member targets and its mapped additional context | One member |
| Combined | All named targets, plus optional additional context when enabled | All members together |

Compare the middle and last conditions to distinguish additional input context
from combined decision making. Composite dependency instructions belong to the
combined meta prompt; independent requests use their own original codebooks.
No earlier predicted labels or gold assignments are supplied as context.

One job represents one composite/configuration/seed in either mode. Batch size
counts source rows, not members. For N rows, B batch size and M members, nominal
full-codebook requests are M × ceil(N/B) independently and ceil(N/B) combined.
Binary requests use the sum of member category counts instead of M. Character
splits, rejection, retries and cancellation affect actual counts.

Combined execution currently requires full-codebook classification. Independent
binary execution requires every member to be multi-label. A shared fallback ID
must exist in every member. Incompatible selections display actionable inline
errors immediately and disable Start. Generated invalid configurations remain
visible with their own errors. Backend validation rejects the whole request before
any jobs are committed; no invalid combinations are silently removed.

## Prompts, validation and retries

The combined compiler uses protocol `composite-v1`. It supplies a coordinating
meta prompt, researcher-authored composite instructions, and each member's original
compiled coding instrument, with its target identified by member key. It preserves
label cardinality, coding criteria and context restrictions. Across members,
category IDs may overlap. Different source rows must never inform one another.

The response shape is `{"results":[{"id":"1","tasks":{"member_key":{"labels":["ID"]}}}]}`,
with every member required and each member's enabled evidence, candidates,
rationale and confidence fields. Both roles and system-message example compilers
are supported. Ordinary examples are explicitly scoped partial annotations;
unrelated examples are never assembled into fabricated composite examples.
Optional complete examples can be authored in the composite editor as JSON.

Evidence and candidate supporting quotes are validated against the respective
member's target only, with offsets relative to that text. Context may inform
interpretation where permitted, but cannot supply evidence spans. Confidence is
per member; no whole-composite probability is invented.

A bad member invalidates that combined item's entire answer, and retries regenerate
all of its members together. Valid other items in the same batch are retained.
Independent member/category components retain their separate retry budgets.
Pause, restart, cancellation and automatic output-budget increases use the existing
durable request machinery. Empty targets produce warnings and receive each pinned
ordinary task's empty-text policy: no labels (the default), N/A outside the label
set, or a chosen category. They consume no model attempts. Available siblings
continue to run; combined prompts request only nonempty targets and merge local
empty-target outcomes into the final tuple. Empty context means unavailable
context. See [RUNTIME_DIAGNOSTICS.md](RUNTIME_DIAGNOSTICS.md#empty-targets-and-context).

## Metrics and saved outputs

The evaluation report selector offers overall and individual member views. Member
views use the existing single/multi-label metrics, confusion matrices, confidence
diagnostics and seed mean/sample SD. Common scoring subsets are computed separately
per member across completed configurations. Overall exact-match accuracy requires
every member to match; complete-item coverage reports all required outputs.
Overall class averages use member-scoped categories, not a new merged codebook.
Accuracy (all) retains the existing failure/fallback policy.

Request usage and runtime belong to the whole job and are counted once. Member
report runtime is explicitly the shared job runtime, not an attributed cost.
Prediction exports keep one row per source item/member/configuration/seed, with
composite ID, member key, pinned task revision and request references. Shared raw
responses, thinking, usage and durations are available in `requests.jsonl`; member
rows do not duplicate those costs. Standalone job results expose `task_results`
beside their parent completion status. Member decisions persist in the existing
components table; no database schema migration is required.

Report ZIPs include member metrics, per-class tables, individual seed runs and
HTML reports. Agreement exports contain both whole-composite and member agreement.
Grouping includes the full composite definition/revisions, mappings, prompting mode
and every query setting except seed. Reusing an evaluated configuration for
prediction preserves the complete evaluated composite and connection snapshot,
while allowing target-dataset column remapping.

## API additions

`POST /api/tasks` and `PUT /api/tasks/{id}?revision=N` accept either the unchanged
`{codebook: ...}` format or:

```json
{
  "composite": {
    "title": "Two constructs",
    "instructions": "Describe the relationships relevant to this study.",
    "members": [
      {"key": "topic", "task_id": "CODEBOOK_1"},
      {"key": "stance", "task_id": "CODEBOOK_2"}
    ]
  }
}
```

The server embeds the resolved codebooks and revisions. Gold registration adds
`members: {key: {text_column, gold_column, mode, separator?, allow_empty?, context_column?}}`.
Evaluation creation accepts either `gold_id` or
`member_gold_ids: {key: "ORDINARY_GOLD_ID"}` for every composite member, never both.
`POST /api/evaluations/validate-gold` accepts the same gold selection plus
`task_id`, without names, models or variants. It checks all rows using a consistent
read snapshot and returns checked-row/member/N/A counts, or an actionable 422.
The latter snapshots aligned annotations into a composite registration in the
same transaction as validation and job creation. Invalid selections leave no
registration, evaluation or queued jobs behind. Named member keys are arbitrary;
the same ordinary registration can be reused for several members.
Job, prediction and experiment-preview requests add
`member_mappings: {key: {text_column, context_column?}}`; the ordinary root text
mapping is ignored for a composite. Queries add `task_execution` (default
`independent`). Report, chart and confidence-chart endpoints accept `member=KEY`.
