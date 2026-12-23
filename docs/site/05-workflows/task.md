---
title: "Workflows"
status: not-started
depends_on:  []
---

## Objective

A superRA project moves through three phases, and you steer each one. The [Quickstart](#/03-quickstart) walks one piece of work through all three; these pages cover one phase at a time.

<div style="margin:1.4em auto;max-width:560px;">
<svg viewBox="0 0 560 324" style="width:100%;height:auto;font-family:var(--font-text);" role="img" aria-label="PLAN, IMPLEMENT, and INTEGRATE phase boxes in a vertical flow down to a finished state, with two dashed 'plan change' edges looping back from IMPLEMENT and INTEGRATE into PLAN.">
  <defs>
    <marker id="ra-loop" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 Z" fill="var(--accent)"/></marker>
    <marker id="ra-down" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 Z" fill="var(--text-mute)"/></marker>
  </defs>

  <path d="M 170 122 C 118 122, 114 46, 168 46" fill="none" stroke="var(--accent)" stroke-width="1.5" stroke-dasharray="5 4" marker-end="url(#ra-loop)"/>
  <path d="M 170 214 C 72 214, 72 34, 168 34" fill="none" stroke="var(--accent)" stroke-width="1.5" stroke-dasharray="5 4" marker-end="url(#ra-loop)"/>

  <line x1="356" y1="70" x2="356" y2="94" stroke="var(--text-mute)" stroke-width="1.5" marker-end="url(#ra-down)"/>
  <line x1="356" y1="162" x2="356" y2="186" stroke="var(--text-mute)" stroke-width="1.5" marker-end="url(#ra-down)"/>
  <line x1="356" y1="254" x2="356" y2="278" stroke="var(--text-mute)" stroke-width="1.5" marker-end="url(#ra-down)"/>

  <g>
    <rect x="170" y="6" width="372" height="62" rx="6" fill="var(--bg-card)" stroke="var(--border)"/>
    <rect x="171" y="14" width="3" height="46" rx="1.5" fill="var(--accent)"/>
    <text x="188" y="29" style="font-family:var(--font-display);font-size:17px;font-weight:700;letter-spacing:.02em;fill:var(--accent);">PLAN</text>
    <text x="188" y="47" style="font-size:13px;fill:var(--text-mid);">scope &middot; task decomposition</text>
    <text x="188" y="62" style="font-size:13px;fill:var(--text-mid);"><tspan style="font-family:var(--font-mono);font-size:11.5px;">superRA/</tspan> task tree</text>
  </g>

  <g>
    <rect x="170" y="98" width="372" height="62" rx="6" fill="var(--bg-card)" stroke="var(--border)"/>
    <rect x="171" y="106" width="3" height="46" rx="1.5" fill="var(--accent)"/>
    <text x="188" y="121" style="font-family:var(--font-display);font-size:16px;font-weight:700;letter-spacing:.02em;fill:var(--accent);">IMPLEMENT<tspan style="font-family:var(--font-text);font-size:11px;font-weight:400;fill:var(--text-mute);"> (per task)</tspan></text>
    <text x="188" y="139" style="font-size:13px;fill:var(--text-mid);">execute with you &middot; self-review</text>
    <text x="188" y="154" style="font-size:13px;fill:var(--text-mid);">independent review where it earns its cost</text>
  </g>

  <g>
    <rect x="170" y="190" width="372" height="62" rx="6" fill="var(--bg-card)" stroke="var(--border)"/>
    <rect x="171" y="198" width="3" height="46" rx="1.5" fill="var(--accent)"/>
    <text x="188" y="213" style="font-family:var(--font-display);font-size:16px;font-weight:700;letter-spacing:.02em;fill:var(--accent);">INTEGRATE</text>
    <text x="188" y="231" style="font-size:13px;fill:var(--text-mid);">Choose results &middot; Sync &middot; Mature record</text>
    <text x="188" y="246" style="font-size:13px;fill:var(--text-mid);">Review refactoring &middot; Execute &middot; Finish</text>
  </g>

  <rect x="298" y="282" width="116" height="36" rx="18" fill="var(--st-ok)" stroke="var(--st-ok-t)"/>
  <text x="356" y="305" text-anchor="middle" style="font-family:var(--font-display);font-size:14px;font-weight:600;fill:var(--st-ok-t);">finished</text>

  <rect x="88" y="75" width="60" height="15" fill="var(--bg)"/>
  <text x="118" y="86" text-anchor="middle" style="font-size:10.5px;font-style:italic;fill:var(--accent);">plan change</text>
  <rect x="44" y="118" width="60" height="15" fill="var(--bg)"/>
  <text x="74" y="129" text-anchor="middle" style="font-size:10.5px;font-style:italic;fill:var(--accent);">plan change</text>
</svg>
</div>

*Each box is a phase. The dashed lines show that a change of plan leads back to planning from any point.*

| Phase | What it does | Say |
|---|---|---|
| **[PLAN](#/05-workflows/01-plan)** | Splits the work into a task tree and shows it to you. The work then starts, unless you told the agent to wait. | `superplan` |
| **[IMPLEMENT](#/05-workflows/02-implement)** | Runs the tasks with you, taking independent review where it earns its cost; autonomous on request. | ask to work a task, or `superimplement` for autonomous |
| **[INTEGRATE](#/05-workflows/03-integrate)** | Protects the results you keep, syncs with your base branch, refactors, and ships. | `superintegrate` |

Say `superra` to let the agent pick up wherever the work stands.

## Run only the phases you need

- **Skip a phase when the work is small.** A self-contained task can skip PLAN; a throwaway experiment can stop after IMPLEMENT. Each phase page says when skipping is reasonable.
- **Re-enter freely.** A discovery mid-implementation or a scope change after integration routes back to PLAN and resumes at the right point, reopening only the tasks the change touches.
- **Existing project: start with onboarding.** Ask the agent to bring the project into superRA; [onboarding](skills/onboarding/SKILL.md) describes the work already done as tasks and records [which script makes which result](#/02-current-results).
