# CCA Schema 0.1 reference implementation

The uploaded CCA Schema 0.1 JSON Schema is bundled unchanged at
cca_lab/schemas/cca-schema-0.1.schema.json. It is the validation authority.
No remote schema retrieval occurs. CCA-Lab supplements Draft 2020-12 validation
with the category-ID uniqueness and example-reference checks required by the standard.

## Authoritative representation

Every ordinary task is stored, returned by the task API and embedded in immutable job
snapshots in this shape:

```json
{
  "codebook": {
    "$schema": "https://cca-schema.org/schema/0.1/schema.json",
    "id": "sentiment-study",
    "version": "0.1.0",
    "title": "Sentiment",
    "description": "Evaluative orientation of a document.",
    "task": {
      "instructions": "Assign the category that best describes the evaluative orientation.",
      "unit_of_analysis": "document",
      "classification_mode": "single_label",
      "categories": [
        {"id": "POS", "label": "Positive", "definition": "Expresses a favorable evaluation."},
        {"id": "OTHER", "label": "Other", "definition": "Does not express a favorable evaluation."}
      ]
    },
    "examples": [
      {"text": "Excellent!", "labels": ["POS"], "explanation": "Explicit positive evaluation."}
    ]
  },
  "empty_text": {"mode": "no_label", "label": null}
}
```

There is no separate original-source copy or parallel editable task definition.
Runtime accessors read the codebook directly. Standard category names and criteria
appear in prompts, but outputs, gold assignments, evidence labels, fallbacks and
metrics reference category IDs.
The `empty_text` policy is CCA-Lab metadata, separate from the standard codebook.
It is pinned with the task revision and can assign no labels, N/A, or an existing
category when a target is unavailable. Empty targets and context raise warnings;
available composite members continue. See [empty-text handling](RUNTIME_DIAGNOSTICS.md#empty-targets-and-context).

## Editor

The editor starts with a blank title, description, instructions and one blank
category. It generates a UUID codebook ID, version 0.1.0 and unit "document".
Complete required fields before saving.

- Codebook identity: title, description, ID, version; optional language, authors,
  maintainers, created/modified dates, citation/DOI references.
- Coding instructions: instructions, unit, single-label/multi-label, permitted context.
- Categories: ID, label, definition; expandable inclusion/exclusion criteria,
  aliases and coding notes. Inclusion/exclusion criteria use two multiline bullet editors; aliases use individual text controls.
- Examples: text, category-ID selection, optional context and explanation.
  One list supports both single-label and multi-label examples.
- Execution settings are configured when creating jobs, separately from the codebook.
- Prompt preview: collapsed independently, generated from current unsaved values.

No ambiguity_rule exists. Put such decisions in instructions or coding_notes.
Multi-label tasks accept zero or more category IDs: [] means no category applies. Single-label tasks require exactly one ID. Gold registrations must enable empty gold cells to interpret blank cells as []. No task-level switch or schema change is needed.

Saving, importing and prompt preview all run the same schema validation.
Errors carry JSON pointers and appear beside affected editor fields.
Changing or removing a referenced category leaves missing IDs visible for correction;
it does not silently reassign example or fallback labels.

Codebook version and dates are researcher-controlled. Saving increments only
the internal CCA-Lab revision. Editing an evaluated instrument as a copy creates
a new codebook ID.

## Interchange and API

- POST /api/tasks: accepts {codebook, empty_text?}. The optional CCA-Lab empty-text policy uses mode `no_label` (default), `not_applicable`, or `default_label` with an existing category ID in `label`.
- PUT /api/tasks/{id}?revision=N: same representation, optimistic revision check.
- POST /api/tasks/preview: same representation; validates and generates messages.
- POST /api/tasks/import-cca: accepts a bare CCA JSON codebook, creating a task with the default empty-text policy. Review that policy in the task editor.
- GET /api/tasks/{id}/export-cca: exports exactly the current codebook.
- "CCA JSON ↓" downloads only the standard codebook.
- "CCA-Lab task JSON ↓" downloads the native {codebook, empty_text} wrapper, retaining the empty-text policy.

CCA import accepts UTF-8/BOM, rejects duplicate keys and limits uploads to 5 MiB.
Schema-allowed values are not trimmed, renamed or silently truncated.
The former limits of 200 categories/examples and 100-character category IDs no
longer apply to codebooks. Model context limits and normal job/data resource limits
remain separate execution constraints.

An unedited import/export preserves the JSON data, including optional metadata
and empty examples/references arrays; serialization whitespace/key ordering may differ.
The editor preserves these optional arrays if originally present.

## Prompt and runtime semantics

A category ID is distinct from its human-facing label and aliases.
Inclusion/exclusion criteria and notes are included explicitly in the prompt.
Reference examples preserve supplied text, labels, explanation and context; no missing output annotations are synthesized. Task context describes how
context may be used; it does not automatically retrieve neighboring documents.

The examples_per_category query parameter now applies to the one CCA examples
list. Examples are considered in codebook order. An example is included only when
all its IDs are below the cap; a multi-label example is emitted once and counts
towards every assigned ID. Zero disables all few-shot examples.

Job configurations control execution without modifying the codebook. Ordinary
prompts use experiment-v3. Composite instruments group pinned ordinary tasks in
CCA-Lab metadata and use composite-v1; the CCA schema is unchanged. See PROMPTS.md,
EXPERIMENTS.md and [COMPOSITES.md](COMPOSITES.md).

## Bundled examples

examples/task.cca.json and task_multi.cca.json can be imported in the UI.
The corresponding task.json/task_multi.json files are native API payloads.
The multi-label example and its gold CSV use an explicit NONE category.
