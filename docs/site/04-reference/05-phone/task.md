---
title: "The Dashboard on a Phone"
status: not-started
depends_on: []
---

## Objective

You can open the dashboard on your phone, a tablet or another computer while it runs on your own computer. This uses [Tailscale](https://tailscale.com), a service that connects your devices privately. Nothing is published on the internet.

## Set it up once

1. Install Tailscale on the computer that holds the project and on the phone, and sign in to the **same account** on both.
2. Ask the agent for "a private dashboard link", or run `./superRA/superra dashboard` in a terminal. If Tailscale is ready, superRA prints a private link that begins with `https`.
3. Open that link on the phone within five minutes. The link works once.
4. Bookmark the page that opens. The phone stays connected for seven days, also when the dashboard restarts. After that, or after the project folder is replaced by a new copy, ask for a new link.

We tested the connection in an iPhone simulator, but not yet on a physical iPhone.

The computer must be on and awake. The dashboard stops twelve hours after its last page was closed, unless a build is running. To keep it running, start it with `--keep-alive`.

Ask for "a private link to the analysis task" to open the phone on one task.

## What it looks like

<img src="../../01-dashboard/attachments/phone-tree.webp" alt="Tree on a phone: the task with its buttons, and a plus sign beside each paragraph." width="390">

*Tree on a phone. **☰** opens the task list. The **+** signs for comments are always visible.*

<img src="../../01-dashboard/attachments/phone-graph.webp" alt="Graph on a phone: the graph above and the page of the edited step below." width="390">

*Graph on a phone. Drag the bar in the middle to give more room to the graph or to the page.*

- **Touch and hold** a file for a quick look, or a row of the task list for its menu.
- **Build, Accept and comments work** as on the computer. The scripts run on the computer, not on the phone.
- **Files open inside the page.** **VS Code** and opening a file in its own program work only on the computer itself.

## Who can open it

Only a browser signed in to your own Tailscale account can connect, and only with a link. Such a browser can read the project's files, write comments and run builds on your computer, so connect only devices that you trust. Do not pass a link on. A new link cancels an earlier one that was not used.

| To | Do this |
|---|---|
| End access on the device you hold | **Sign out**, at the top of the page. On a phone, open **⌄** beside the title first. |
| See the connected devices | `./superRA/superra dashboard browsers` |
| End access for one, or for all | `./superRA/superra dashboard revoke ID`, or `revoke all` |
| Keep the dashboard on this computer only | `./superRA/superra dashboard --local`, which also ends remote access to a running dashboard until you stop it, or the [setting](#/04-reference/06-settings) that does so every time |

## If no link appears

- Check that Tailscale is connected on the computer, and that MagicDNS and HTTPS certificates are switched on in your Tailscale account.
- `tailscale serve status` shows whether another program uses the same address. superRA leaves existing addresses alone.
- If the dashboard was started with `--local`, or from a copy of the project with remote access off, run `./superRA/superra dashboard stop` and open it again from the copy you want.
- If the page asks for a token, run `./superRA/superra dashboard pair` on the computer and type in the token it prints.

Only a Tailscale login that belongs to a person can connect; a device registered under a tag cannot. Safari must be allowed to store data for the page. On a shared Tailscale network, you can also restrict who reaches the address with [access rules](https://tailscale.com/docs/features/access-control/grants). Avoid `--host` for remote use, because it opens the dashboard to the network without any sign-in. Keep the address for this dashboard alone, because another service there could read what the browser stored.
