---
title: "Add Your Own Script"
status: not-started
depends_on: []
---

## Objective

Tell the agent which script to add, what it reads and what it writes:

```text
Add code/table4.do to superRA as a step. It reads data/returns.dta
and writes tables/table4.tex.
```

The agent makes the two entries described below. Reading them helps you to check that nothing is missing.

## The step

The step is a short block in the task's file, below the text that describes the method:

````markdown
## Details

Average the monthly returns by firm.

```repro
name: make-table4
title: "Make Table 4"
runner: stata
script: code/table4.do
deps:
  - data/returns.dta
outs:
  - tables/table4.tex
```
````

| Line | Meaning |
|---|---|
| `name` | A short name that stays the same. Links and commands use it. |
| `title` | What the dashboard shows. Changing it does not make the step stale. |
| `runner` | Which program runs the script, as set in the next section |
| `script` | The script. It counts as an input. |
| `deps` | Every other file the script reads: data, and scripts that it calls. `data/raw/*.csv` stands for all matching files. |
| `outs` | Every file or folder the script writes |

- **List every file the script reads.** superRA [does not notice a change](#/04-reference/02-current-build-accept-stop) in any other file. If the script loads another script that is not listed, the step's page shows a warning with the line to add.
- **List an output in one step only.** If two scripts write the same file, superRA reports an error.
- **Paths start at the project folder,** and the script runs from there. A `cd` or `setwd` to a folder on your own computer would break the step for a coauthor.
- **Steps connect by themselves.** If another step writes `data/returns.dta`, superRA draws the arrow and runs that step first when it is out of date.

A new step reads **never run** until you build it. If you already have the result and trust it, ask the agent to accept it with your reason.

## The program that runs it

Each language needs one setting, once per project, in `superRA/config.yaml`. `{script}` stands for the script's path.

```yaml
reproduction:
  runners:
    stata: sh code/run_stata.sh {script}
    r: Rscript {script}
    python: python3 {script}
    julia: julia --project=. {script}
```

For another language, add a line with the command that you would type yourself. A step can also give its whole command as `cmd: ...` in place of `runner` and `script`; then list the script under `deps`.

superRA relies on the program to report whether the script failed. R, Python and Julia do so by themselves when a script stops with an error. An error that the script catches and passes over does not count.

### Stata

Stata can finish without reporting a failure even when the do-file stopped with an error. A table that it wrote before the error would then look current. The Stata setting above therefore calls a small script that reads Stata's log. Save it as `code/run_stata.sh`, or ask the agent to:

```sh
#!/bin/sh
# Run a do-file. Fail if its log shows an error or does not reach the end.
edition=StataMP
stata="/Applications/Stata/$edition.app/Contents/MacOS/$edition"
log="$(basename "$1" .do).log"
rm -f "$log"
"$stata" -e do "$1"
cat "$log"
grep -q '^end of do-file' "$log" && ! grep -Eq '^r\([0-9]+\);' "$log"
```

- **For another edition,** change `StataMP` in the third line to `StataSE` or `StataBE`. If Stata is not in the usual folder, change the fourth line too.
- **On Linux,** write `stata=stata-mp` in the fourth line, and `-b` in place of `-e`.
- **Do not end the do-file with** `exit, STATA`. The log would then lack the line `end of do-file` that the script looks for.
- **The log** `table4.log` appears in the project folder. Its text is also on the step's page.

## The same step in R, Python and Julia

Only `runner` and `script` differ:

| Language | `runner` | `script` |
|---|---|---|
| R | `r` | `code/table4.R` |
| Python | `python` | `code/table4.py` |
| Julia | `julia` | `code/table4.jl` |

- **Python:** `python3` uses the Python you have installed. If the project has its own environment, name it, as in `.venv/bin/python {script}`.
- **Julia:** `--project=.` uses the packages listed in the project folder. Files read with `include` are found without listing them when the path is written out in the script.

## A check

A check tests a result and writes no file. It passes when its script ends without an error and fails when the script stops with an error, for example through `assert` in Stata or `stopifnot` in R. Declare it like a step, with `kind: check` and without `outs`:

```yaml
name: check-table4
kind: check
runner: stata
script: code/check_table4.do
deps:
  - tables/table4.tex
```

[Guard a key result](#/07-utility-skills/02-reproducibility) describes when a check is worth having.

## Two entries that record a decision

Adding or removing either one makes no step stale.

```yaml
name: make-paper
cmd: sh code/make_paper.sh
deps:
  - code/make_paper.sh
  - paper/paper.tex
ignored_deps:
  - code/show_progress.sh
outs:
  - path: paper/paper.pdf
    may_skip: true
```

- **`ignored_deps`** lists code that the script loads but that cannot change the result. The warning about this file goes away. superRA then does not notice a change in it, nor in the code that only this file loads.
- **`may_skip: true`** is for a program that leaves a file as it is when nothing has changed, as `latexmk` does with a PDF. Without this line, the step [reads stale](#/04-reference/02-current-build-accept-stop) after such a run, because the file was not written.

Less common entries, such as a longer `description`, parameters or paths that differ between computers, are in the [full list](skills/task-tree/references/task-file-contract.md#reproduction-section).
