# Demo script

A live walkthrough of PragMattie PMO in about 20 minutes. It tells one story: agents do the
drafting, people make the decisions, the rules decide which is which, and every step leaves a
record. It ends with the record of how this app itself was built, and with the offer.

Everything shown is invented: the clients, the people and the projects. Say so once, at the start.

Updated after the first rehearsal (2026-12-16/17) and the changes it led to, so it describes the
app as it is now. Timings are targets; the second, timed rehearsal will correct them. Lines marked
**Check in rehearsal** are things still to confirm on stage.

## Before the audience arrives (30 minutes ahead)

1. In the `.env` at the repository root (Docker Compose reads only that one, not `apps/api/.env`),
   change the existing `AGENT_MODE` and `ORCHESTRATOR_MODE` lines to `enforce`, with
   `ANTHROPIC_API_KEY` set. Change the lines that are there rather than adding new ones: when a key
   appears twice, the later line wins. Leave the daily cap at its default unless you have changed
   it on purpose.
2. Start the stack and reset it:

   ```powershell
   .\scripts\demo.ps1 up
   .\scripts\demo.ps1 reset -Apply
   .\scripts\demo.ps1 check
   ```

   The check must end with no failures. A warning about modes means the agents won't act live:
   fix `.env` and run `up` again.
3. Open `.demo\passwords.txt` on your own screen only. Never show it.
4. Time the warm-up. The agents start as soon as the reset is done. In the first minutes they
   draft the intake, the ethics review, a plan, a proposal and a status report, propose risks, and
   the simulated client answers. The risk agent's scoring then waits **15 minutes** in its holding
   window before it happens on its own, and section 3 holds it live. So start the audience about
   **5 minutes** after the reset: with the opening (sections 1 and 2, about 3 minutes) you reach
   section 3 well inside the window. If you start late, show the Hold first in section 3.
5. Give each role **its own Chrome profile** (or a separate browser), each open at
   http://localhost:5173, but don't sign in yet (step 6). Never use two windows or tabs of one
   profile, and not two private windows of one browser either: a profile keeps one session cookie,
   so signing in as the Sponsor there signs the Project Manager out of every window of it. The demo follows one Project Manager:
   - **Alex Morgan (Project Manager)** (`demo.project.manager@pragmattie.example`)
   - **Priya Calloway (Sponsor)** (`demo.sponsor@pragmattie.example`)
   - **Casey Whitlock (Auditor)** (`demo.auditor@pragmattie.example`)
   - **Jordan Ellery (Admin)** (`demo.admin@pragmattie.example`), for the Agents page only

   The other Project Manager, Sam Reyes (`demo.project.manager.2@pragmattie.example`), only raised
   the seeded change request; you don't sign in as them.
6. **Sign in just before you start**, at the end of the warm-up, once in each role's profile, so
   you never type a password in front of the audience. A session lasts **30 minutes** from sign-in
   and is not renewed while you use it, so a profile signed in earlier can run out partway through
   the demo (about 20 minutes). If a profile shows **Sign in** with "Your session expired. Please
   sign in again.", sign in again in that same profile (off screen if you can) and carry on.
7. Close every other tab and notification. Zoom the browser to 125% so the back row can read it.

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

- Point out the three clients and the projects at each stage. Depot Routing Modernization is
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

- **A risk waiting in a holding window**: "happens at HH:MM unless you hold it". Show it first,
  while its window is still open. Explain the window:

  > Low-stakes steps happen on their own, but only after fifteen minutes, and anyone with the role
  > can stop them. Holding needs a written reason, and the reason goes in the record.

  Press **Hold** on one and type a short reason.

- **A status report to publish** for Depot Routing. Open it. The agent wrote the words; every
  number comes from the project's own records. Point out **Steps to publish**: review each
  section, save your edits, clear the flags. Confirm each section, or edit one sentence and press
  **Save edited text** (text is saved only on purpose; leaving with an unsaved edit asks first).
  Then **Publish**.

  > The agent drafts, but only a person publishes. That's not a setting I can switch off; it's in
  > the code.

- **A change request** on Depot Routing: "Move the pilot three days for the depot's stock count",
  raised by the other Project Manager, Sam Reyes. Read the cost, then decide it (approve or reject;
  say why out loud).

**Check in rehearsal:** which of these items are in the inbox after a 5-minute warm-up, and whether
the status report draft has arrived (it depends on the daily cap and the order of agent calls).

## 4. Intake and the approval gate (3 minutes)

Open **Intake**.

- **Referral Letter Triage**: a request that came in with no value case. The intake agent has
  drafted the value case and the readiness check. Open it and show the draft is marked as the
  agent's.
- **Branch Queue Insights**: a request that uses AI on data rated yellow, so it is high-impact
  work. Show its **ethics review**:

  > This organization has no ethics reviewer on staff today, so a simulated reviewer sits in the
  > seat, and it is labeled as simulated everywhere it appears. The gate won't open until that
  > review is clear.

Switch to **the Sponsor**. Open the Inbox and the **approval gate** for Branch Queue Insights.

- Show the checks the code has already verified (value case, readiness, yellow areas with owners)
  and the two that only a person can tick (the value justifies the cost; the people are available).
- Tick them and press **Pass**. The dialog asks for the **Project manager** (choose Alex Morgan)
  and a reason. Back on the Board, the request moves to Planning.

> The sponsor can't pass a gate on a request they raised themselves. Gates are always a person's
> call: the agents can't pass one, whatever their settings say.

If the ethics reviewer still has open objections after its re-review, the sponsor can approve past
them in the same step: the Pass dialog shows **Approve despite open objections**, with a **Reason
to overrule** box for each objection, above the gate's own reason. Type one short reason each and
pass. Every overrule and the decision are recorded together, with the sponsor's name.

> The sponsor can overrule the reviewer, but only in writing, one reason per objection, and that
> record sits next to the decision.

If the objections are still with the Project Manager, show their answer instead: the request's
ethics review says what to answer (change the work, or explain why it should stand).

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
- Review them, **rejecting one first**: pick one that doesn't matter, press **Reject**, give a
  reason and press **Reject risk**. Then **Open** the others. Do it in that order because opening is
  final: an open risk can be closed later, but never rejected. Each decision is yours, and each one
  is logged with your name.

Switch to **the Sponsor**. Open the **go-ahead gate** for Member Onboarding Portal. All the checks
are green now. Tick the two person checks and pass it. The project moves to Delivery.

> The gate wasn't blocked by a person's opinion. It was blocked because risks existed that no
> person had looked at. That's the rule: nothing unreviewed goes into delivery.

**Check in rehearsal:** how many risks the agent proposes, and whether reviewing them takes too
long on stage. If it does, review them before the audience arrives and show the gate passing only.

## 7. Delivery and the risk register (2 minutes)

As **the Project Manager**, open **Depot Routing Modernization**.

- Milestones: two of four reached, "Route data ready" a few days late.
- Spend against the plan and its contingency.
- **Status reports**: the report you published in section 3, and its **One-page executive
  view**.

Open **Risks** for Depot Routing.

- Show the heat map.
- Re-score the Low risk "Route planning calls cost more than budgeted" so it becomes Medium:
  select it, press **Edit**, raise **Probability (1 to 5)** from 2 to 4 (score 8) and press
  **Save**.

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
> simulated client and reviewer, each labeled. I can filter it, and export it.

- Filter to **An agent**, then to **Simulated client or reviewer**, to show they're labeled apart
  from people. A person is named with their role.
- Filter to **v1 governance**.

Open **Portfolio**, then the **PragMattie Sync** project, with its read-only banner. Its plan says
what is **Not recorded in the v1 import** (shown as what the earlier system never kept, not as
gaps), and its gates show v1's own decision ("Decided by v1 governance") rather than criteria run
today.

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
- **A profile is back at Sign in with "Your session expired":** its 30 minutes ran out. Sign in
  again in that profile and go back to where you were.
- **The Board or the Inbox says it "isn't available yet":** a policy file failed to load. Run
  `.\scripts\demo.ps1 check` in a terminal off screen.
- **Anything else:** switch to the recorded backup and narrate over it.

## After the demo

```powershell
.\scripts\demo.ps1 down
```

- Delete `.demo\passwords.txt`.
- Set `AGENT_MODE` and `ORCHESTRATOR_MODE` back to `off` in `.env` unless you are rehearsing again.

## After each rehearsal

Reset before the next run, even if nothing went wrong:

```powershell
.\scripts\demo.ps1 reset -Apply
.\scripts\demo.ps1 check
```

Passing gates moves the seeded projects to new stages, so the next run would start in the wrong
place; until you reset, `check` warns that "seeded projects have moved stage". The reset also
gives the demo users new passwords: just before the next run, sign each profile in again with the
new password from `.demo\passwords.txt`.

## Rehearsal checklist

First rehearsal (untimed): run on 2026-12-16/17. Its findings are folded into this script.

Second rehearsal (timed), on local MySQL after `reset -Apply` and `check`:

- [ ] Each role signed in in its own browser profile, and none signed out by another.
- [ ] Signed in at the end of the warm-up, no profile's session expired before section 11.
- [ ] The pre-demo check reaches the web app inside Docker (the web check passes).
- [ ] After a 5-minute warm-up, the inboxes in sections 3 to 6 hold what the script says, and the
      risk in its holding window can still be held in section 3.
- [ ] Every section's steps work as written; record anything that doesn't as an issue.
- [ ] Note the time of each section and adjust the targets above.

Recorded backup: a screen recording of the whole script, kept outside the repository.
