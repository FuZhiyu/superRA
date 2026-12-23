---
title: "reproducibility"
status: not-started
depends_on: []
---

## Objective

This skill makes the agent record, for every table and figure it keeps, the script that produces it and the files the script reads. After any change, you and the agent can then see [which results are current](#/02-current-results). It also helps you to protect the results that matter most.

Ask the agent in plain language:

```text
Which results does this edit to the panel builder affect?
Rebuild the GRS table.
What is out of date, and how long would it take to rebuild?
Accept the panel as it is; I checked the row counts against last week's run.
```

## What the agent does by itself

- **It declares a step for each script it keeps,** next to the method in the task file. A result enters the task's `## Results` only once its steps are current.
- **It rebuilds quick steps and asks before slow ones.** About a minute counts as quick.
- **It accepts a result by itself only when the changed lines prove that the result cannot move,** as with a comment, a blank line or a logging line. It records the reason and tells you.
- **It leaves a script that only one task uses stale,** and tells you, instead of rerunning it.
- **It asks before downloading** a file that is kept online only.

The exact rule is in [rerun-or-accept.md](skills/reproducibility/references/rerun-or-accept.md). What Build, Accept and Stop do is in the [reference](#/04-reference/02-current-build-accept-stop).

## Read a check beside the method it tests

In the [showcase analysis](superRA/showcase-analysis/02-analysis/task.md), one step writes a table comparing two models. A second step checks the headline finding. Here is a shortened example.

````markdown
## Details

Use the GRS test to assess whether all 25 pricing errors are jointly zero.
Verify that the test rejects both models at 1%, that FF3 has a smaller GRS statistic
and that its mean absolute pricing error is at most half of CAPM’s.

```repro
name: check-grs-headline
title: "Verify the model comparison"
kind: check
runner: uv
script: superRA/showcase-analysis/analysis/check_grs.py
deps:
  - superRA/showcase-analysis/data/grs_results.csv
```

## Results

The test rejects both models. FF3’s mean absolute pricing error is
44% of CAPM’s. See the [estimates](../data/grs_results.csv) and
[headline check](#step-check-grs-headline).
````

The `repro` block connects the check to the step that writes the table. [Add your own script](#/04-reference/03-add-a-script) explains each line.

## Guard a key result

A refactor can pass every test while a headline coefficient slides from 0.42 to 0.31. At the [Protect stage](#/05-workflows/03-integrate) the agent proposes what to keep and how to guard it; you choose for each key result.

- **Permanent documentation** — the result recorded in its permanent home. Often enough on its own.
- **Plus a drift test** — a check step that reads the saved output and fails when the value leaves a tolerance. Worth it for a headline number.
  - Tolerances follow the quantity: a basis-point spread and a t-statistic get different bands, each with a stated reason.
  - Each test is proven to fail when the protected value is perturbed.

**A failing drift test waits for you.** Later integration runs the drift tests, and a failure blocks until resolved. If the result really moved, that is a research decision; the agent updates the expectation only after you make it.

You can also ask at any time: "pin the spread in `analysis/term-structure` and guard it, tolerance 1 bp".

The full skill is [`reproducibility`](skills/reproducibility/SKILL.md).
