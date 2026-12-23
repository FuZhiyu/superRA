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

If both files set the same thing, the project's file wins. Options that you type, such as `--local`, come before both. Settings that only one file has are combined. A list in the project's file replaces the whole list in yours. Keep passwords out of both files, because commands appear in results and exports.

## What you can set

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
| `reproduction.vars` | Names for places that differ between computers. Here `${DATA}/returns.dta` in a step means the folder named by `MY_DATA_FOLDER`, which each coauthor sets once in the terminal's settings. |
| `reproduction.env_deps` | Files that count as an input of every step. List a file with package versions here if an update should make every result stale. |
| `reproduction.normalize` | How superRA cleans an output before it compares it. By default it removes dates from PDF files, so that an identical figure counts as identical. `"off"` switches this off. |

The full list is in the [task-file rules](skills/task-tree/references/task-file-contract.md#project-config).

## Start and stop the dashboard

| Command | Effect |
|---|---|
| `./superRA/superra dashboard` | Opens the dashboard, or the one already running for this project |
| `... dashboard --local` | Opens it for this computer only |
| `... dashboard --keep-alive` | Keeps it running when no page is open. Otherwise it stops after twelve hours. |
| `... dashboard --port 8900` | Uses this port number |
| `... dashboard stop` | Stops it |

- **To change how a running dashboard was started,** stop it first and open it again. Only `--local` also works on a running dashboard.
- **To update superRA,** use the [commands in the README](README.md#claude-code). After that, opening the dashboard replaces the older one, unless a build is running or the new one would start with other options or other remote access. In these cases the older one stays, and one line tells you to run `superra dashboard stop` and then open the dashboard the way you usually do.
- **To use an editor based on VS Code,** set `SUPERRA_EDITOR` in your terminal's settings, for example to `cursor`. The **VS Code** button then opens that editor.
- **One dashboard serves all working copies** of a repository. Each browser tab shows one of them.
