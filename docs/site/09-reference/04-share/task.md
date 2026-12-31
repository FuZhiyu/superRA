---
title: "Share with a Coauthor"
status: not-started
depends_on: []
---

## Objective

A coauthor without superRA can read your project as one web page. Ask the agent to "export the dashboard to a file I can send", or press **Share** on a task to save that task and its subtasks. Send the file by email or put it in a shared folder. It opens in any browser, without superRA, an account or an internet connection.

## What your coauthor sees

| In the file | Not in the file |
|---|---|
| Every task that you exported, with its text, math and figures | **Build**, **Accept**, **Run check** and **Approve** |
| Tree and Graph, **Find** and **Filter** | Your comments, and **+** to add one |
| The state of each result, and the reason it is out of date | **Open file**, **Open `task.md`** and **VS Code** |
| What each step reads and writes, and its command | Data files and previews. Figures appear in the text, and files in a task's `attachments/` folder open from **Attachments** in the task list. |

The words **Offline copy** at the top mark such a file. It shows the project at the moment you made it and does not change afterwards. Send a new one after more work.

## How their comments get back to you

The file cannot send anything back. Your coauthor replies as usual, by email or in a call, and can name the task or step concerned. Then either:

- give the message to the agent: "My coauthor sent these comments. Add each one to the task it is about", or
- open your own dashboard and enter them with **+**.

A coauthor who uses superRA too needs no file. The tasks, comments and states are saved in the project's git repository. Your coauthor sees them after you commit and push and they pull, and so does your coauthor's agent. The states match if data kept outside git is the same on both computers. Use the same superRA version.

## Before you send it

The file contains everything in the tasks, the last lines that each script printed, and the attachments. Open it and look for confidential data, subject names and unpublished results that the reader should not see.

superRA removes the location of the project from your copy. A path inside the project starts at the project folder, an input kept elsewhere appears as the step names it, such as `${DATA}/prices.csv`, and any other path is cut to its last part. This also holds inside logs, text files and Office files. A figure, PDF, data file or zip that visibly names a folder on your computer is left out, with a note. Your user name or a folder name can still remain in a few places. If the reader should not see them:

1. **Look at the PDFs and pictures yourself.** superRA does not change text inside a PDF or drawn in a picture.
2. **Ask the agent to search the saved file** for your user name and for the names of your folders. They can remain where a script printed them alone, as in a list of files, in a path that starts with `../` and leads out of the project, or in a path that is broken over two lines or has spaces or brackets in it.
3. **Correct the source, not the copy.** Change what the script prints or draws, build the step again, and click **Share** again.

## From a terminal

```bash
./superRA/superra dashboard export --output dashboard.html
./superRA/superra dashboard export --subtree 02-analysis --output analysis.html
```

For a project on GitHub, `./superRA/superra dashboard artifact setup` adds a workflow that makes a new export at each push.
