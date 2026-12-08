# Demo script

A live walkthrough of PragMattie PMO in about 20 minutes. It tells one story: agents do the
drafting, people make the decisions, the rules decide which is which, and every step leaves a
record. It ends with the record of how this app itself was built, and with the offer.

Everything shown is invented: the clients, the people and the projects. Say so once, at the start.

This is a draft for rehearsal (roadmap item 10.4). Timings are targets; the first rehearsal will
correct them. Lines marked **Check in rehearsal** are things nobody has seen work yet.

## Before the audience arrives (30 minutes ahead)

1. In `.env`, set `AGENT_MODE=enforce` and `ORCHESTRATOR_MODE=enforce`, with `ANTHROPIC_API_KEY`
   set. Leave the daily cap at its default unless you have changed it on purpose.
2. Start the stack and reset it:

   ```powershell
   .\scripts\demo.ps1 up
   .\scripts\demo.ps1 reset -Apply
   .\scripts\demo.ps1 check
   ```

   The check must end with no failures. A warning about modes means the agents won't act live:
   fix `.env` and run `up` again.
3. Open `.demo\passwords.txt` on your own screen only. Never show it.
4. Let the agents run for at least **ten minutes** before you start. In that time they draft the
   intake, the ethics review, a plan, a proposal and a status report, propose risks, and the
   simulated client answers. Every inbox you show depends on this.
5. Open four browser profiles (or private windows), each signed in at http://localhost:5173, so you
   never type a password in front of the audience:
   - **Demo Project Manager** (`demo.project.manager@pragmattie.example`)
   - **Demo Sponsor** (`demo.sponsor@pragmattie.example`)
   - **Demo Auditor** (`demo.auditor@pragmattie.example`)
   - **Demo Admin** (`demo.admin@pragmattie.example`), for the Agents page only
6. Close every other tab and notification. Zoom the browser to 125% so the back row can read it.

Project ids change on every reset, so always open projects from **Projects** or **Portfolio**,
never by typing a URL.

## 1. The question (1 minute)

No screen yet, or the Portfolio in the background.

> Most organizations are adding AI agents to their delivery work. The question isn't whether the
> agents can draft a plan or a status report. They can. The question is who decides, and how you
> would know afterwards. This is a project office where agents do the drafting and people make the
> calls, and the rules about which is which are written down, enforced in code, and visible on
> every screen. Everything you'll see is invented: the clients, the people, the projects.

## 2. The portfolio and the board (2 minutes)

**As the Project Manager**, open **Portfolio**.

- Point out the three clients and the projects at each stage. Depot Routing Modernisation is
  flagged at risk; mention you'll come back to it.
- Point out the PragMattie Sync project with the **Imported** chip, and say you'll explain it at
  the end.

Open **Board**.

> Each column is a stage, and between the stages are gates. A gold edge means a person holds this
> card. A dashed teal edge means an agent is working on it. Nothing moves across a gate without a
> person.

## 3. The inbox: what the agents did while we talked (3 minutes)

Still as the Project Manager, open **Inbox**.

> I reset this system before you arrived and let the agents run. This is what they've left for me.
> Every item has the reason it's here, the facts behind it, a recommendation written by code, not
> by the model, and the decision form right here.

Show, in this order, whichever of these are present:

- **A status report to publish** for Depot Routing. Open it. The agent wrote the words; every
  number comes from the project's own records. Publish it.

  > The agent drafts, but only a person publishes. That's not a setting I can switch off; it's in
  > the code.

- **A change request** on Depot Routing: "Move the pilot three days for the depot's stock count".
  Read the cost, then decide it (approve or reject; say why out loud).
- **A risk waiting in a holding window**: "happens at HH:MM unless you hold it". Explain the
  window:

  > Low-stakes steps happen on their own, but only after fifteen minutes, and anyone with the role
  > can stop them. Holding needs a written reason, and the reason goes in the record.

  Press **Hold** on one and type a short reason.

**Check in rehearsal:** which of these items are in the inbox after ten minutes, and whether the
status report draft has arrived (it depends on the daily cap and the order of agent calls).

## 4. Intake and the approval gate (3 minutes)

Open **Intake**.

- **Referral Letter Triage**: a request that came in with no value case. The intake agent has
  drafted the value case and the readiness check. Open it and show the draft is marked as the
  agent's.
- **Branch Queue Insights**: a request that uses AI on data rated yellow, so it is high-impact
  work. Show its **ethics review**:

  > This organization has no ethics reviewer on staff today, so a simulated reviewer sits in the
  > seat, and it is labelled as simulated everywhere it appears. The gate won't open until that
  > review is clear.

Switch to **the Sponsor**. Open the Inbox and the **approval gate** for Branch Queue Insights.

- Show the checks the code has already verified (value case, readiness, yellow areas with owners)
  and the two that only a person can tick (the value justifies the cost; the people are available).
- Tick them and pass the gate. Back on the Board, the request moves to Planning.

> The sponsor can't pass a gate on a request they raised themselves. Gates are always a person's
> call: the agents can't pass one, whatever their settings say.

**Check in rehearsal:** that the ethics review is clear by the time you get here. If it raised an
objection, it sits in the Project Manager's inbox: show that instead, as the system working.

## 5. Planning, the proposal and the simulated client (3 minutes)

Switch back to **the Project Manager**. Open **Projects**, then **Patient Intake Redesign**.

- Show the proposal the agent drafted. Point out that it can't invent figures: every number in the
  text is a token filled from the plan.
- Submit it. It enters a fifteen-minute window before it goes to the sponsor, so you can still
  stop it.

Open **Clinic Rota Assistant**.

> This client isn't real either. A simulated client answers proposals by rules, not by a model,
> so the demo can show the whole loop. It accepted this proposal a few minutes ago.

Show the accepted proposal and the record of who accepted it (simulated).

## 6. The go-ahead gate (2 minutes)

Open **Member Onboarding Portal**: the client accepted its proposal and its plan is within budget.

> While we were talking, the risk agent read this plan and proposed risks of its own. Watch what
> that does to the gate.

- Open **Risks** for this project. Show the agent's proposed risks.
- Review them: open the ones that matter, reject one that doesn't. Each decision is yours, and
  each one is logged.

Switch to **the Sponsor**. Open the **go-ahead gate** for Member Onboarding Portal. All the checks
are green now. Tick the two person checks and pass it. The project moves to Delivery.

> The gate wasn't blocked by a person's opinion. It was blocked because risks existed that no
> person had looked at. That's the rule: nothing unreviewed goes into delivery.

**Check in rehearsal:** how many risks the agent proposes, and whether reviewing them takes too
long on stage. If it does, review them before the audience arrives and show the gate passing only.

## 7. Delivery and the risk register (2 minutes)

As **the Project Manager**, open **Depot Routing Modernisation**.

- Milestones: two of four reached, "Route data ready" a few days late.
- Spend against the plan and its contingency.
- **Status reports**: the report you published in section 3, and its **one-page executive
  version**.

Open **Risks** for Depot Routing.

- Show the heat map.
- Re-score the Low risk ("Model spend") so it becomes Medium.

  > A Medium risk escalates to the sponsor. Nobody had to remember to tell them: the rule did.

## 8. Close-out (1 minute)

Switch to **the Sponsor**. Open **Yard Camera Pilot**, in closure.

- Show the closure report: a benefit measured, a benefit with an owner, and the lessons.
- Open the **close-out gate**, tick the last check and pass it. The project closes.

Mention **Statement Archive Move** in one line: closed earlier, its closure report frozen, a
rejected change kept for history.

## 9. The trail, and who built this (2 minutes)

Switch to **the Auditor**. Open **Decisions**.

> Everything you just watched is here: every decision by a person, by an agent, and by the
> simulated client and reviewer, each labelled. I can filter it, and export it.

- Filter to **Agent**, then to **Simulated**, to show they're labelled apart from people.
- Filter to **v1 governance**.

Open **Portfolio**, then the **PragMattie Sync** project, with its read-only banner.

> One last thing. This application, and the CRM it was demonstrated with before it, were built by
> AI agents. Every change they made was risk-scored, tiered, reviewed and gated by an earlier
> governance system, and that system's record of the build is imported here, read-only: the
> milestones, the gates, the cost of every agent run. The rules you just watched govern the work
> that built them.

## 10. The rules on every screen (1 minute)

On any page, press **Rules** in the header.

> Every screen lists the rules it follows. If someone asks why the system did something, the
> answer isn't hidden in the code.

Click **Every feature and rule** to open the Standards page, and filter by one rule.

## 11. The offer (30 seconds)

Click **Work with us** in the footer, then **Present**.

Say the three offers and the line about how we work, in your own words. Press **Esc** when you
take questions.

## If something goes wrong

- **An inbox is empty:** the agents haven't run. Check the Agents page (as Admin) for the modes and
  the last run. If the daily cap was reached, say so: it's a feature, not a fault.
- **A gate refuses with a list of unmet checks:** read the list out. That is the system working.
- **The Board or an inbox shows "unavailable":** a policy file failed to load. Run
  `.\scripts\demo.ps1 check` in a terminal off screen.
- **Anything else:** switch to the recorded backup and narrate over it.

## After the demo

```powershell
.\scripts\demo.ps1 down
```

- Delete `.demo\passwords.txt`.
- Set `AGENT_MODE` and `ORCHESTRATOR_MODE` back to `off` in `.env` unless you are rehearsing again.

## Rehearsal checklist

First rehearsal (untimed), on local MySQL after `reset -Apply` and `check`:

- [ ] `demo.ps1 up`, `reset -Apply`, `check` and `down` all work on Windows.
- [ ] The pre-demo check reaches the web app inside Docker (the web check passes).
- [ ] After ten minutes of agents, the inboxes in sections 3 to 6 hold what the script says.
- [ ] The offer page prints on one landscape page (print preview).
- [ ] Every section's steps work as written; record anything that doesn't as an issue.

Second rehearsal (timed): note the time of each section and adjust the targets above.

Recorded backup: a screen recording of the whole script, kept outside the repository.
