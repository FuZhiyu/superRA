---
title: "Settings"
status: not-started
depends_on: []
---

## Objective

superRA works without any settings, apart from the line that says [how to run each language](#/04-reference/03-add-a-script). Ask the agent to change a setting, or edit the file yourself.

## Two files

| File | Applies to |
|---|---|
| `superRA/config.yaml` in the project | This project, for every coauthor. It is saved in git. |
| `~/.config/superra/config.yaml` in your home folder | All your projects, on this computer |

A setting that is in only one of the two files applies. For example, if your own file sets `r` and the project's file sets `stata`, both work. If both files set the same thing, the project's file wins. Options that you type, such as `--local`, come before both files. If both files have a list such as `env_deps`, only the project's list counts. Keep passwords out of both files, because commands appear in results and exports.

## What you can set

This block shows the form of each setting. Add only the lines you need; do not copy the whole block.

```yaml
dashboard:
  tailscale: "off"
reproduction:
  runners:
    r: Rscript {script}
  vars:
    DATA:
      env: MY_DATA_FOLDER
  env_deps: [renv.lock]
  normalize:
    "*.pdf": "off"
```

| Setting | Effect |
|---|---|
| `dashboard.tailscale` | `"off"` keeps the dashboard on this computer. `auto`, the default, also offers it to [your other devices](#/04-reference/05-phone) if Tailscale is ready. |
| `reproduction.runners` | The command for each language |
| `reproduction.vars` | Names for places that differ between computers. Here `${DATA}/returns.dta` in a step means the folder named by `MY_DATA_FOLDER`, which each coauthor sets once in the terminal's settings. On a computer where it is not set, superRA reports an error for the project. |
| `reproduction.env_deps` | Files that count as an input of every step. List a file with package versions here if an update should make every result stale. Adding or removing a file here also makes every step stale at once. |
| `reproduction.normalize` | How superRA cleans an output before it compares it. By default it [removes the dates inside PDF files](#/04-reference/02-current-build-accept-stop). `"off"` switches this off. |

The full list is in the [task-file rules](skills/task-tree/references/task-file-contract.md#project-config).

## Start and stop the dashboard

| Command | Effect |
|---|---|
| `./superRA/superra dashboard` | Opens the dashboard, or the one already running for this project |
| `... dashboard --local` | Opens it for this computer only |
| `... dashboard --keep-alive` | Keeps it running when no page is open. Otherwise it stops twelve hours after its last page was closed, unless a build is running. |
| `... dashboard --port 8900` | Uses this port number |
| `... dashboard stop` | Stops it |

- **To change how a running dashboard was started,** stop it first and open it again. Only `--local` also works on a running dashboard.
- **To update superRA,** use the [commands in the README](README.md#claude-code). After that, open the dashboard as usual, and the new version replaces the one that is running. The old one stays if a build is running, or if it was started with other options, such as `--local`. A line in the terminal then tells you to run `./superRA/superra dashboard stop` and open the dashboard again.
- **To use an editor based on VS Code,** set `SUPERRA_EDITOR` in your terminal's settings, for example to `cursor`. The **VS Code** button then opens that editor.
- **One dashboard serves all working copies** of a repository. Each browser tab shows one of them.
