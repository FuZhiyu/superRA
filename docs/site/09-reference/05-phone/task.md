---
title: "The Dashboard on a Phone"
status: not-started
depends_on: []
---

## Objective

You can open the dashboard on your phone, a tablet or another computer while it runs on your own computer. This uses [Tailscale](https://tailscale.com), a service that connects your devices privately. Nothing is published on the internet.

**Before you connect a device, think about restricted data.** A connected device can open the project's files, and also the inputs that steps read from other folders on your computer, such as a licensed database extract. It can write comments, approve tasks and run builds. If git keeps several working copies of the project on your computer (*worktrees*), it can switch to each of them. If the data may be seen only on your computer, do not connect a device, and [switch this off](#/09-reference/06-settings). The setting in your own settings file covers all your projects, unless a project's file says otherwise.

## Set it up once

1. Install Tailscale on the computer that holds the project and on the phone, and sign in to the **same account** on both.
2. Ask the agent for "a private dashboard link", or run `./superRA/superra dashboard` in a terminal. If Tailscale is ready, superRA prints a private link that begins with `https`.
3. Open that link on the phone within five minutes. The link works once.
4. Bookmark the page that opens. The phone stays connected for seven days, also when the dashboard restarts. After that, or after the project folder is replaced by a new copy, ask for a new link.

We tested the connection in an iPhone simulator, but not yet on a physical iPhone.

The computer must be on and awake. The dashboard also [stops by itself](#/09-reference/06-settings) some hours after its last page was closed, unless you start it with `--keep-alive`.

Ask for "a private link to the analysis task" to open the phone on one task.

## What it looks like

<img src="../../02-dashboard/attachments/phone-tree.webp" alt="Tree on a phone: the task with its buttons, and a plus sign beside each paragraph." width="390">

*Tree on a phone. **☰** opens the task list. The **+** signs for comments are always visible.*

<img src="../../02-dashboard/attachments/phone-graph.webp" alt="Graph on a phone: the graph above and the page of the edited step below." width="390">

*Graph on a phone. Drag the bar in the middle to give more room to the graph or to the page.*

- **Touch and hold** a file, task or step in a list or in the graph for a quick look, or a row of the task list for its menu.
- **To switch between working copies** of the project, tap the title. The line beside the title names the copy you are in. The menu lists the others, and closes when you choose one.
- **Build, Accept, Approve and comments work** as on the computer. The scripts run on the computer, not on the phone.
- **Files open inside the page.** **VS Code** and opening a file in its own program work only on the computer itself.

## Who can open it

Only a browser signed in to your own Tailscale account can connect, and only with a link. Do not pass a link on. A new link cancels an earlier one that was not used.

| To | Do this |
|---|---|
| End access on the device you hold | **Sign out**, at the top of the page. On a phone, tap the title first. |
| See the connected devices | `./superRA/superra dashboard browsers` |
| End access for one, or for all | `./superRA/superra dashboard revoke ID`, or `revoke all` |
| Keep the dashboard on this computer only | `./superRA/superra dashboard --local`, which also ends remote access to a running dashboard until you stop it, or the [setting](#/09-reference/06-settings) that does so every time |

## If it does not work

The agent can check all of this for you: "The dashboard gives no private link. Find out why."

| Cause | What to do |
|---|---|
| Tailscale is not connected on the computer | Open the Tailscale app there and sign in |
| **MagicDNS** is off. It gives your computer a name, which the link contains. | Open the [DNS page](https://login.tailscale.com/admin/dns) of your Tailscale account and click **Enable MagicDNS** |
| **HTTPS certificates** are off. With a certificate, the phone can tell that it has reached your computer, and Safari accepts the page. | On the same page, click **Enable HTTPS**. Tailscale then puts the name of your computer in a public register, so rename the computer first if its name is confidential. |
| Another program already uses the address. `tailscale serve status` lists them. superRA leaves them alone. | Stop the other program, then open the dashboard again |
| The dashboard was started with `--local`, or from a copy of the project where remote access is off | Run `./superRA/superra dashboard stop` and open it again from the copy you want |
| The phone asks for a token | Run `./superRA/superra dashboard pair` on the computer and type in the token it prints |
| The phone cannot connect and mentions *browser storage* or *service workers*. The browser may not save its sign-in. | Use a normal tab, not a private one. In the iPhone's settings for Safari, switch off **Block All Cookies**. |

## If other people share your Tailscale network

A research group or a university can have one Tailscale network for many people and computers.

- **Other members cannot open your dashboard.** superRA accepts only the account that the computer is signed in with.
- **A shared server may not work.** An administrator can register a computer under a label, called a *tag*, instead of a person. superRA gives no link on such a computer, because it cannot tell who owns it.
- **An administrator can also limit** which devices reach your computer, with [access rules](https://tailscale.com/docs/features/access-control/grants).
- **Do not use `--host`.** It opens the dashboard to everyone on the network, without a sign-in.
- **If you offer other programs through Tailscale,** give each its own port, the number at the end of the address. The phone keeps its sign-in under the address of the dashboard, and another program at the same address could read it.
