# Agents

Each product agent proposes; a person decides, and the record shows who. Each agent's limits are
written here and enforced in its code. The agent registry (milestone P8) will hold this later.

## Risk agent

Code: `apps/api/app/agents/risk_agent.py`. Run by `POST /api/v1/projects/{id}/risks/suggest`
(`project:write`), from the **Suggest risks** button on the Risks page.

**What it reads.** One project's name, stage, status and client (name and industry); the
project's current risks (title, kind, category and status); the starter risk library; and the
probability and impact scales from the risk policy; and (item 7.7) lessons from closed projects
that a person recorded and offered as a suggested risk, those from projects that use AI first
when this one does, then newest first, at most 20 and at most 12,000 characters in all (the
oldest in that order are left out first). It never sees people's names or email
addresses. Project text is passed to the model inside tagged data blocks that the prompt marks as
data, not instructions, and `<`, `>` and `&` in it are escaped so it can't close a block.

**What it may write.** Only in `AGENT_MODE=enforce`: new risks with status `proposed`,
`source = agent`, no probability, impact, score or band, and a response plan that carries the
agent's reason and suggested scores for the person who decides. A risk that came from a lesson
names it (`source_lesson_id`); a lesson id the agent wasn't shown is dropped in code. Each saved risk gets an audit row
(agent `risk_register`, action `create`, `by: risk_agent`). In `shadow` it saves no risk.

**What it never does.** Open, reject, accept or close a risk; set a risk's real score; change an
existing risk except as its scoring task allows (below); send anything outside the system; or run
on a schedule. A person opens or rejects each proposal.

**When it stops and asks.** A risk it marks ethical or reputational comes back unscored with
`needs_judgement`, whatever probability and impact the model suggested: a person scores it.

**Modes.** `off` refuses (409) and calls nothing. `shadow` calls Claude and returns the proposals
without saving them. `enforce` saves them as proposed risks. `?dry_run=true` returns the exact
request and a cost ceiling and calls nothing, in `shadow` or `enforce`.

**Model.** `RISK_AGENT_MODEL`, default `claude-sonnet-5-5`. One call per run, with the JSON
returned through structured outputs (a strict JSON schema); no sampling parameters are sent. The
key comes only from `ANTHROPIC_API_KEY`.

**Caps, enforced in code.**

- At most 5 proposals; the rest are dropped.
- `RISK_AGENT_MAX_TOKENS` output tokens (default 4096).
- Probability and impact clamped to 1 to 5.
- Dropped: anything outside the schema; a kind, category, objective or response outside the risk
  vocabulary, or a response that doesn't fit the kind; a title already on the project (any
  status) or repeated within the run; text over its length limit.
- Cost ceiling for a dry run: one input token per byte of the serialized request, plus
  `max_tokens` of output, at `RISK_AGENT_INPUT_USD_PER_MTOK` and `RISK_AGENT_OUTPUT_USD_PER_MTOK`
  (defaults $2 and $10 per million tokens), rounded up to the cent.

**Record.** Every run that calls Claude writes one `pmo_audit` row, agent `risk_agent`, subject the
project, success or failure: model, prompt version, tokens, cost, the proposals, what code dropped
and why, what it adjusted (clamped scores, judgement risks left unscored) and the ids of risks it
saved. A failed run (an API error, output that isn't valid JSON or stopped early) is a 502, saves
no risk and records the error. A dry run or a refused run calls nothing and records nothing.

### Risk agent: scoring one risk (item 6.7)

Run by `POST /api/v1/projects/{project_id}/risks/{risk_id}/suggest-score` (`project:write`), with
the same modes and dry run as above, and by the orchestrator's `score_risk` step, which calls the
same code (`risk_agent.score`).

**What it reads.** One `proposed`, unscored risk (kind, category, title, cause, effect, objectives
and response), its project (as above) and the probability and impact scales. No people. The text
goes in escaped data blocks, as above.

**What it may write.** Only in `enforce`: the suggestion on the risk (`suggested_probability`,
`suggested_impact`, a one-sentence reason for each, the model and the run's audit row), never the
real probability, impact, score, band or status. In `shadow` nothing on the risk changes.

**When it stops and asks.** A risk marked `needs_judgement`, one a person has scored and one that
isn't proposed are refused (409) before any call. When it judges a risk ethical or reputational it
saves no score: the risk is marked `needs_judgement` (a `risk_register` row with its reason), so
a person scores it and the agent is never asked again.

**Caps, enforced in code.** One call; probability and impact clamped to 1 to 5; each reason cut to
one sentence; score and band computed from the risk policy, never from the model.

**What happens next** (the orchestrator, following the autonomy policy). A Low suggestion becomes
an `open_low_risk` window: when it ends, unless the project manager held it, the risk is opened
with the suggestion as its score through the open route's code, if it is still proposed,
unscored, not `needs_judgement` and the suggestion is unchanged; otherwise a skipped row says why.
The opening row has `trigger = orchestrator`, `window_minutes` and `suggested_audit_id`. A Medium
or High suggestion is an inbox item for the project manager to open it or change the score, since
opening it escalates it to the sponsor. A person's own score always wins over a suggestion.
A person's edit to the title, cause or effect clears the suggestion in the same write (the edit's
audit row records it as `suggestion_cleared`), so a pending window is cancelled or skips and
`score_risk` is planned again for the new text. A risk marked `needs_judgement` never shows an
agent score: the inbox and the risk page leave the suggestion out.

**Record.** One `pmo_audit` row per call, agent `risk_agent`, subject the risk, task `score`,
success or failure: model, prompt version, tokens, cost, the score and what code adjusted. A failed
run is a 502 and saves nothing.

## Intake agent

Code: `apps/api/app/agents/intake_agent.py`. Run by `POST /api/v1/requests/{id}/draft`
(`project:write`, a `draft` request only), from the **Draft with the agent** button on a request.

**What it reads.** One draft request's text (title, what was asked for, the problem, the outcome
and known risks), its client's name and whether it uses AI. It never sees people's names or email
addresses. All of it goes to the model inside one `<request>` data block that the prompt marks as
data, not instructions; it is JSON-encoded and `<`, `>` and `&` in it are escaped so it can't
close the block.

**What it may write.** Only in `AGENT_MODE=enforce`: the request's value case (benefits with
measures and targets, a cost range and how it was estimated, strategic fit) and, for a request
that uses AI, its readiness check (a rating and note for problem, approach and data, and actions
with no owner or date). Each is saved with `source = agent` and no confirmation, and replaces only
a section the request doesn't have yet or one no person has confirmed; a confirmed section is
left alone and named as skipped. In `shadow` it saves nothing.

**What it never does.** Confirm a section; rate an area green; give an action an owner or a date;
submit, withdraw or decide on a request; send anything outside the system; or run on a schedule.
An agent's draft counts only once a person saves it, which confirms it; a person's save needs an
owner and a due date on every action, and a request can't be submitted until then.

**When it stops and asks.** A green rating is saved as yellow with a note that a person must rate
it. An ethical, legal or reputational concern is named in that area's note (or the value case's
strategic fit) with a note that a person must judge it; the agent is told never to turn one into
a number or a cost.

**Modes.** `off` refuses (409) and calls nothing. `shadow` calls Claude and returns the proposal
without saving it. `enforce` saves it as above. `?dry_run=true` returns the exact request and a
cost ceiling and calls nothing, in `shadow` or `enforce`.

**Model.** `INTAKE_AGENT_MODEL`, default `claude-sonnet-5-5`. One call per run, with the JSON
returned through structured outputs (a strict JSON schema); no sampling parameters are sent. The
key comes only from `ANTHROPIC_API_KEY`.

**Caps, enforced in code.**

- At most 10 benefits and 10 actions per area; the rest are dropped.
- `INTAKE_AGENT_MAX_TOKENS` output tokens (default 4096).
- Money: a decimal string of at least 0 with at most 2 places that fits the column, saved with 2
  places; the low end not above the high end, and both or neither. Otherwise the cost range is
  dropped and a person fills it in.
- Dropped: anything outside the schema (an unknown key, a benefit without a description, an area
  with a rating, note or concern outside the vocabulary, text over its length limit), and a
  readiness check for a request that doesn't use AI.
- Cost ceiling for a dry run: one input token per byte of the serialized request, plus
  `max_tokens` of output, at `INTAKE_AGENT_INPUT_USD_PER_MTOK` and
  `INTAKE_AGENT_OUTPUT_USD_PER_MTOK` (defaults $2 and $10 per million tokens), rounded up to the
  cent.

**Record.** Every run that calls Claude writes one `pmo_audit` row, agent `intake_agent`, subject
the request, success or failure: the data it read, model, prompt version, tokens, cost, the
proposal, what code dropped and why, what it changed (green saved as yellow, concerns left to a
person) and which sections it saved or skipped. The row shows in the request's history. A failed
run (an API error, output that isn't valid JSON or stopped early) is a 502, saves nothing and
records the error. A dry run or a refused run calls nothing and records nothing.

## Proposal agent

Code: `apps/api/app/agents/proposal_agent.py`. Run by `POST /api/v1/projects/{id}/proposal/draft`
(`project:write`, a `draft` proposal only), from the **Draft with agent** button on a proposal.

**What it reads.** One proposal's project: its name, its client's name, its brief (purpose,
objectives, scope in and out), its assumptions that aren't known to be wrong, its plan (scope in
and out, estimate line labels, milestones and deliverables) and the risks the proposal shows
(title and response only). The plan's structured values (the total, estimate line amounts and
milestone dates) reach it only as tokens, never as values. Free text from the brief and the plan
(purpose, objectives, scope, assumptions, descriptions) goes to it as written, so it may contain a
figure or a date; anything of that kind the agent copies into its draft is removed by the rule in
"Figures through tokens" below. It never sees people's names or email addresses, a risk's score
or band, or the brief's budget and dates.
All of it goes to the model inside one `<project>` data block that the prompt marks as data, not
instructions; it is JSON-encoded and `<`, `>` and `&` anywhere in it (the brief, the client's
name, risk titles, estimate line labels) are escaped so it can't close the block.

**What it may write.** Only in `AGENT_MODE=enforce`: the proposal's text sections (summary, scope
in, scope out, assumptions and terms). Each is saved as `source = agent`, unreviewed, and shows
"Agent draft, not reviewed" until a person edits it (it becomes a person's) or confirms it as it
is (`POST .../proposal/sections/{section}/confirm`, `draft` only; who and when are recorded and
audited). A draft replaces only a section that is empty or still an unreviewed agent draft; a
section a person edited or confirmed, or one prefilled from the plan, is kept, and the answer
names what was replaced and what was kept. Refreshing from the plan never changes who wrote a
section. In `shadow` it saves nothing.

**Figures through tokens.** The agent writes `{total}`, `{line:N:amount}`, `{milestone:N:name}`,
`{milestone:N:date}` or `{deliverable:N}`, and code puts in the plan's value (`$1,650.00`,
`1 March 2027`); a token in doubled braces, such as `{{total}}`, is filled in the same way with no
braces left over. Any other token, and every date or amount in the agent's own text, is removed and
recorded, even one that matches the plan. That is wider than the proposal checker reads: as well
as its forms, a month and year ("March 2027"), a day and month ("30 June", "June 30"), a numeric
date ("15/03/2027", "03-15-2027"), a quarter ("Q3 2027", "Q3"), a year on its own ("in 2027"), and
a number next to a currency word, code or sign either way round ("50000 dollars", "USD 50000",
"$40k", "40k"). Counts such as "3 workshops" or "2 phases" stay. The checker itself is unchanged;
it then runs on the result and its flags come back with the draft.

**Nothing recorded.** When a section's source data is empty (no assumptions; no scope in, or no
scope out, in either the brief or the plan), the agent writes one plain sentence saying so, such as
"No assumptions were recorded for this project.", rather than leaving it empty. If it returns
nothing for such a section anyway, code puts in that sentence and records the section under
`nothing_recorded` in the run's audit row. The sentence is saved as an unreviewed agent draft like
any other, so a person reviews it before submit. A section whose source data is not empty and
comes back empty is still left empty, and the orchestrator's step fails as before.

**What it never does.** Change the price, the estimate lines, the milestones, the deliverables or
the risks shown; write about risks (the proposal shows them from the register, so it can't restate
one or its score); submit, approve, confirm or mark anything sent; choose a price; or run on a
schedule. Submit is refused (409, naming the sections, audited) while any section is still an
unreviewed agent draft.

**Modes.** `off` refuses (409, audited) and calls nothing. `shadow` calls Claude and returns the
draft, with the checker's flags on the proposal as it would be, without saving it. `enforce` saves
it as above. `?dry_run=true` returns the exact request and a cost ceiling and calls nothing. A
proposal that isn't a draft is refused (409, audited).

**Model.** `PROPOSAL_AGENT_MODEL`, default `claude-sonnet-5-5`. One call per run, with the JSON
returned through structured outputs (a strict JSON schema); no sampling parameters are sent. The
key comes only from `ANTHROPIC_API_KEY`.

**Caps, enforced in code.**

- `PROPOSAL_AGENT_MAX_TOKENS` output tokens (default 4096).
- A section longer than 2000 characters once its tokens are filled in, or left empty once figures
  are removed, is dropped.
- Dropped: anything outside the schema (an unknown key, a section that isn't text or null).
- Cost ceiling for a dry run: one input token per byte of the serialized request, plus
  `max_tokens` of output, at `PROPOSAL_AGENT_INPUT_USD_PER_MTOK` and
  `PROPOSAL_AGENT_OUTPUT_USD_PER_MTOK` (defaults $2 and $10 per million tokens), rounded up to the
  cent.

**Record.** Every run that calls Claude writes one `pmo_audit` row, agent `proposal_agent`,
subject the proposal, success or failure: the data it read, model, prompt version, tokens, cost,
the draft, what code removed (figures, dates, unknown tokens), filled in (each token and its value)
or dropped, and which sections it replaced or kept. A failed run (an API error, output that isn't
valid JSON, misses a section or stopped early) is a 502, saves nothing and records the error. A dry
run or a refused run calls nothing; a refused run is recorded as a person's refused attempt (agent
`proposal`).

## Planner agent

Code: `apps/api/app/agents/planner_agent.py`. Run by `POST /api/v1/projects/{id}/plan/draft`
(`project:write`, a project in planning that isn't cancelled), and by the orchestrator's
`draft_plan` step, which calls the same code.

**What it reads.** One project's brief (purpose, objectives, scope in and out, wanted-by date,
budget range), its assumptions that aren't known to be wrong, its stakeholders' roles (never their
names or email addresses), its open risks' titles, today's date, and the plan as a re-draft would
leave it: its scope, contingency and reporting plan, and the milestones, deliverables and estimate
lines it keeps. All of it goes to the model inside one `<project>` data block that the prompt
marks as data, not instructions; it is JSON-encoded and `<`, `>` and `&` are escaped so it can't
close the block.

**What it proposes.** Scope in and out text, 2 to 6 milestones with target dates, deliverables
each tied to a milestone (one of its own, `draft:N`, or one the plan keeps, by its `ref`),
estimate lines (description, category, amount) and a reporting period and due day.

**What it may write.** Only in `AGENT_MODE=enforce`. Its milestones, deliverables and estimate lines
are saved with `source = agent`, and the plan page marks each one with an "Agent draft" chip until a
person edits or confirms it (`POST /api/v1/projects/{id}/plan/confirm`, one item or all of them,
audited; it marks them `person` without changing them). The plan's scope in, scope out and reporting
plan are filled only when empty; the audit row names which were filled and which were left alone. A
re-draft replaces only the agent's own items: anything a person added or edited is `source = person`
(an edit through the plan routes marks it so) and stays, items that existed before the agent are a
person's, and an agent milestone that a person's deliverable is tied to is kept as it is. Replacing
the old items and saving the new draft happen in one commit, with the run's audit row, so a failure
leaves the old plan as it was. In `shadow` it saves nothing and the answer says what it would have
done.

**Limits, enforced in code.**

- Anything outside the schema is dropped and recorded: an unknown key (an `owner`, say), an item
  that isn't an object or misses a key, text that is empty or too long, an unknown category, an
  amount that isn't a positive decimal string, a deliverable tied to no known milestone, a period
  and due day that don't fit together.
- Dates: a milestone after the brief's wanted-by date is moved to it, and the move is noted; a
  milestone dated today or earlier is dropped, with the deliverables tied to it, and noted. If
  fewer than 2 milestones are left, the run fails: it saves nothing and records why, so the
  orchestrator retries and then hands the step to a person.
- Money: amounts are rounded to cents (noted). The plan's total, computed as the plan page
  computes it (the lines plus the contingency), must stay at or under the brief's top budget. If
  it wouldn't, the agent's largest lines are brought down to a common level, to the cent, until
  it fits, and each change is noted; a person's lines are never changed. If a person's lines alone
  leave no room, no agent lines are saved, and that is noted.
- Owners: each milestone's owner is the project's project manager, set by code; the model has no
  owner field.
- At most 6 milestones, 12 deliverables and 12 estimate lines per draft; the rest are dropped and
  noted.
- `PLANNER_AGENT_MAX_TOKENS` output tokens (default 8192). Cost ceiling for a dry run as for the
  other agents, at `PLANNER_AGENT_INPUT_USD_PER_MTOK` and `PLANNER_AGENT_OUTPUT_USD_PER_MTOK`
  (defaults $2 and $10 per million tokens), rounded up to the cent.

**What it never does.** Choose a milestone owner, change a person's item, the contingency or the
budget, or approve, submit or send anything. The plan stays a proposal until a person takes it
through the go-ahead gate.

**Modes.** `off` refuses (409, audited) and calls nothing. `shadow` calls Claude and returns the
draft without saving it. `enforce` saves it as above. `?dry_run=true` returns the exact request
and a cost ceiling and calls nothing. A project that isn't in planning, or is cancelled, is
refused (409, audited).

**Model.** `PLANNER_AGENT_MODEL`, default `claude-sonnet-5-5`. One call per run, with the JSON
returned through structured outputs (a strict JSON schema); no sampling parameters are sent.

**Record.** Every run that calls Claude writes one `pmo_audit` row, agent `planner_agent`, subject
the project, success or failure: the data it read, model, prompt version, tokens, cost, the draft
as code kept it, what code dropped or changed, and what it created, removed, kept, filled and left
alone. A failed run (an API error, output that isn't valid JSON or misses a part, too few
milestones, or an error while saving) is a 502, saves nothing and records the error. A refused
run is recorded as a person's refused attempt (agent `project`).

## Status report agent

Code: `apps/api/app/agents/status_report_agent.py` (item 7.4). Run by
`POST /api/v1/projects/{id}/status-reports/{rid}/draft` (`project:write`, a `draft` report only),
and by the orchestrator's `draft_status_report` step once a report is due.

**What it reads.** One draft report: its period, its figures (key, label, kind, value and what
each counts) and its ratings with the rule behind each; the project's name, brief (purpose,
objectives, scope in and out) and plan (scope in and out, milestones and deliverables by name,
description and status, each milestone with the keys of its figures); the period's decisions from
the audit log (change requests approved or rejected, risks accepted and risks escalated, with
their reasons); the text of the newest published report of an earlier period that hasn't been
withdrawn; and any section a person has already written. It never sees people's names or email
addresses. All of it goes to the model inside one `<report>` data block that the prompt marks as
data, not instructions, with `<`, `>` and `&` escaped.

**What it may write.** Only in `AGENT_MODE=enforce`: the report's five text sections (summary, done
this period, planned for next period, issues, decisions needed from the sponsor). Each is saved as
`source = agent`, unreviewed, and shows "Agent draft, not reviewed" until a person changes its text
(it becomes theirs) or confirms it as it is
(`POST .../status-reports/{rid}/sections/{section}/confirm`, `report:publish`, `draft` only; who
and when are recorded and audited). A draft replaces only a section that is empty or still an
unreviewed agent draft; a section a person edited or confirmed is kept, and the answer names what
was replaced and what was kept. The orchestrator's run fills only empty sections. In `shadow` it
saves nothing.

**Numbers only as figure keys.** The agent writes `{{key}}` for one of the report's figures
(`{{spend_to_date}}`, `{{next_period_start}}`) and code puts in the figure's value, in a form the
checker reads as that figure (`$1,650.00`, `12.50%`, `8 March 2027`). A key the report doesn't
have, or any digit outside a key, refuses the whole run: nothing is saved and the error is
recorded. The checker then runs on the filled-in text, and any flag refuses the run too. The
next period's start, end and due day are figures (from the plan's reporting fields), so the agent
and a person can name them in "planned for next period".

**Gaps.** Where the records don't explain something (why a milestone is late, what a change was
for), the agent says that the reason isn't recorded and puts it under issues, or under decisions
when the sponsor must decide, for the project manager to fill in, rather than guessing.

**What it never does.** Set or change a rating or a figure (its schema has neither, and code reads
the figures from the records), publish, withdraw, confirm or send anything. Publishing is refused
(409, naming the sections, audited) while any section is still an unreviewed agent draft.

**Modes.** `off` refuses (409, audited) and calls nothing. `shadow` calls Claude and returns the
draft without saving it. `enforce` saves it as above. `?dry_run=true` returns the exact request
and a cost ceiling and calls nothing. A report that isn't a draft is refused (409, audited).

**Model.** `STATUS_REPORT_AGENT_MODEL`, default `claude-sonnet-5-5`. One call per run, with the JSON
returned through structured outputs (a strict JSON schema); no sampling parameters are sent.

**Caps, enforced in code.** `STATUS_REPORT_AGENT_MAX_TOKENS` output tokens (default 4096). A
section longer than 4000 characters once its keys are filled in refuses the run. Anything outside
the schema is dropped and recorded. Cost ceiling for a dry run as for the other agents, at
`STATUS_REPORT_AGENT_INPUT_USD_PER_MTOK` and `STATUS_REPORT_AGENT_OUTPUT_USD_PER_MTOK`.

**Record.** Every run that calls Claude writes one `pmo_audit` row, agent `status_report_agent`,
subject the report, success or failure: the data it read, model, prompt version, tokens, cost, the
draft, the figure keys it used, and which sections it replaced or kept. A failed run (an API error,
invalid JSON, a stray number, an unknown key, a checker flag) is a 502 from the route, saves
nothing and records the error. A refused run is recorded as a person's refused attempt (agent
`status_report`).

## Closure agent

Code: `apps/api/app/agents/closure_agent.py` (item 7.7). Run by
`POST /api/v1/projects/{id}/closure-report/draft` (`project:write`), from **Draft with the agent**
on the closure report page, and once per project by the orchestrator's `draft_closure_report`
step after the project enters closure (filling only empty sections).

**What it reads.** One closure report's figures (key, label, kind, value and what each counts);
each value case benefit (measure, value before, target and date, and the value now or the date to
measure it, as a person entered them, with the figure key for that date once the figures hold
it); the project's name and brief; its published status reports
(newest six), decided change requests, risks and gate decisions; the lessons already on the
project; and any section a person wrote. No people's names or emails.

**What it may write.** Only in `AGENT_MODE=enforce`, and only for a project in closure: the three
text sections (what was delivered, how it compares with the value case, what remains), each an
unreviewed agent draft, replacing only an empty section or its own unreviewed draft; and at most
five lessons with status `suggested`. One audit row per run (agent `closure_agent`).

**What it never does.** Enter a benefit's value now or its date (the schema has no such field, and
anything outside the schema is dropped), change a figure, record, discard or offer a lesson as a
suggested risk, decide the close-out gate, or send anything. A person reviews each section and
records or discards each lesson; the sponsor closes the project.

**Numbers.** Only as figure keys (`{{final_spend}}`), filled in by code. A section with an unknown
key or any other digit refuses the run, and nothing is saved; the checker then runs on the
filled-in text. A lesson that breaks the same rule is dropped.

**Model and caps.** `CLOSURE_AGENT_MODEL`, default `claude-sonnet-5-5`, one call per run with a
strict JSON schema and no sampling parameters; `CLOSURE_AGENT_MAX_TOKENS` output tokens (default
4096); a section at most 4000 characters; costs from `CLOSURE_AGENT_INPUT_USD_PER_MTOK` and
`CLOSURE_AGENT_OUTPUT_USD_PER_MTOK`. A failed run is recorded and changes nothing.

## Simulated ethics reviewer

Code: `apps/api/app/agents/ethics_reviewer_agent.py` (item 8.4); the seat's rules are in
`apps/api/app/ethics.py`. Run only by the orchestrator's `ethics_review` step, for high-impact AI
work at the approval and go-ahead gates, and only while no active user holds the ethics reviewer
role: a real reviewer always takes the seat.

**What it reads.** The request's description, value case and readiness check (ratings and notes),
and for a project its open risks and its plan's scope, milestones and deliverables; on a
re-review, its earlier objections with the project manager's answers. No people's names or emails.

**What it may write.** Only in `AGENT_MODE=enforce` with the orchestrator enforcing: one review
row (no objection, or objections each with what to change), reviewer `simulated` and no user, and
one audit row per run (agent `ethics_reviewer_agent`). Everything it records is labelled
"Simulated ethics review" on the gate page, in the inbox, on the board and in the decision log.

**What it never does.** Answer or overrule an objection, tick or decide a gate, or review while an
ethics reviewer is on staff. Each objection is its own inbox item for the project manager; after
the one re-review, any still open go to the subject's sponsor (for a project, the one it names),
who may overrule one with a written reason. A review round is the first review, the project
manager's answers and the one re-review: while it is open, changes to the value case, readiness
check, risks or plan don't restart it (the re-review reads them as they are then). Once a round
has ended (clear, or decided by the sponsor), a later change to them starts a new round. Work that
no longer meets any high-impact trigger has no seat, whatever reviews exist.

**Model and caps.** `ETHICS_REVIEWER_AGENT_MODEL`, default `claude-sonnet-5-5`, one call per run
with a strict JSON schema and no sampling parameters; `ETHICS_REVIEWER_AGENT_MAX_TOKENS` output
tokens (default 2048); at most five objections, each point and change cut to 500 characters; one
review and at most one re-review per review round. A dry run (`dry_run`) builds
the exact request and its cost ceiling and calls nothing. A failed run is recorded and changes
nothing.

## Orchestrator

Code: `apps/api/app/orchestrator.py`. Run by `python -m app.orchestrator once` (one pass) or
`python -m app.orchestrator run` (a pass every `ORCHESTRATOR_INTERVAL_SECONDS`, default 30, until
Ctrl+C; a pass that fails, say because the database is unreachable, is logged and the loop tries
again at the next interval), or by `POST /api/v1/orchestrator/run` (admin only, `orchestrator:run`), which runs one
pass. It runs locally only. It is not an agent itself: it calls no model, and moves work between
the agents and people as the autonomy policy (`policies/autonomy.yaml`) says.

**What it reads.** Every open request (`draft` or `submitted`), every project in planning or
delivery that isn't cancelled, and their risks, proposals and change requests, as they are now;
the autonomy policy, the risk policy (for a risk's band) and the go-ahead gate's checks. From
these the next-step engine (`next_steps`, rules only) gives each subject's next steps: a step id,
a plain reason ("the plan is incomplete: ...", "the proposal is approved and waiting to be sent"),
how it runs now (`agent`, `window` or `person`) and who or what it waits on. The inbox and the
board use the same function.

**What it may do alone.** Only in `ORCHESTRATOR_MODE=enforce` and `AGENT_MODE=enforce`:

- run an `agent` step through the same code the **Draft with agent** buttons use (the intake,
  risk and proposal agents), with no person as the actor and `trigger = orchestrator`;
- open a `window` step as a pending action with its due time, and run it once the window has
  passed with no hold;
- open one inbox item for a `person` step, for the role the policy names (or, for a risk's
  acceptance, the role it is escalated to), and close it once the step is no longer needed.

A step whose agent isn't built, has no action yet ("no agent does this yet"), is switched off in
the policy, or can't run because `AGENT_MODE` isn't `enforce`, goes to a person instead. So does a
`score_risk` step for a risk marked as needing judgement, and an agent step that already ran once
but is still open. A step already done, pending or in the inbox is not repeated.

An inbox item opened only because the agent couldn't act (switched off, not built, or `AGENT_MODE`
not `enforce`) gives way once it can: the next pass that finds the step's agent available again
cancels the item ("agent available again", with when) and handles the step as normal. Items opened
for any other reason (a person step, a hold, a judgement call, retries used up) stay open.

**Status reports (item 7.4).** For a project in delivery, `draft_status_report` applies once
today is on or after the latest period's due day and that period has no report: the step creates
the period's draft (no person; its own audit row, agent `status_report`, `trigger = orchestrator`)
and the status report agent drafts its text. Only the latest due period is drafted, never an
older one, and each period only once: not when it has a published report, when the agent has
already drafted one of its reports, or when its only reports were withdrawn. A draft a person
already made gets only its empty sections drafted. `publish_status_report` gives every other
draft to the project manager's inbox to review and publish.

**Report flags (item 7.5).** Three person steps, limited in working days by `flags` in the
reporting policy file. `report_overdue_pm` goes to the project manager when a period of a project
in delivery has no published report `overdue_pm` working days after its due day;
`report_overdue_sponsor` goes to the sponsor too after `overdue_sponsor` days, also counted from
the due day, so weekly, fortnightly and monthly plans are treated alike. `report_unread`
goes to the sponsor when the project's sponsor hasn't opened a published report `unread` working
days after it was published. A report published and then withdrawn leaves its period not overdue,
and a withdrawn report is never unread. No agent ever takes or clears a flag (the loader refuses
any other mode or role): an item leaves the Inbox at once when the report is published or the
sponsor opens its one-page view, and the next pass closes it, with an audit row for each raise
and each close.

**Acceptance (item 7.6).** Once the project manager offers a deliverable for acceptance,
`client_acceptance` is that deliverable's step (subject `deliverable`) until its offer has an
answer. For a simulated client, the simulated client answers after `SIMULATED_CLIENT_DELAY_MINUTES`
with `agents.simulated_client.acceptance_answer` (`accepted`, or `not_accepted` with a fixed "what
is missing" that says it is simulated); its answer is `source = simulated`, has no person, and is
labelled "Simulated client" wherever it shows. A real client's answer goes to the project
manager's inbox to record, and a project with no client goes to the sponsor, who accepts. When
every code check of the acceptance gate is met for a project in delivery (every deliverable in the
latest baseline accepted, every milestone reached, no change request waiting, no open escalation
above the project manager), `pass_gate` asks the sponsor for the acceptance gate; the step and its
inbox item name the gate (`gate_id`), so the Inbox opens the acceptance gate rather than the
go-ahead gate.

**What it never does.** Decide a gate, approve, return or mark sent a proposal, record a real
client's answer, accept a risk, decide a change request, publish a status report or clear a report flag,
whatever the policy says: those steps, and any
step no agent may do, always go to a person. It never sends anything outside the product. It
never deletes an inbox item: items close as `done` or `cancelled` with when and why.

**Holding.** `POST /api/v1/orchestrator/actions/{id}/hold` stops a pending action. Only the step's
`who` role may hold it, with a reason of at least 10 characters; the action becomes `held` and the
step an inbox item. The hold is a person's decision, so its audit row has `trigger = human` and
that person as `actor_user_id`. A refusal (wrong role, a short or missing reason, not pending) is
a `rejected` audit row.

A pass doesn't hold the action's row lock while its agent runs: it commits after the cap check,
calls the agent, then re-reads the action and finishes only if it is still `pending`. So a hold
made during the call returns at once. If a person held the action meanwhile, the hold stands: the
agent's changes are rolled back, its run row is written again as `skipped` with
`applied: false` (keeping its tokens and cost, which still count against the daily cap), and the
pass records the run as not applied.

**Modes.** `ORCHESTRATOR_MODE=off` (the default) does nothing. `shadow` records what it would do,
as `skipped` audit rows, and changes nothing: a row is written when a step and subject first
appear, and again only when the reason or route changes. Only shadow rows count here, so
switching from `enforce` to `shadow` records each step once. `enforce` acts as above.

**Caps and retries, enforced in code.**

- At most `ORCHESTRATOR_MAX_AGENT_CALLS` agent runs per pass (default 5, and never more than 20).
- `ORCHESTRATOR_DAILY_CAP_USD` (default 5.00): once the cost of today's (UTC) agent runs with
  `trigger = orchestrator`, summed from the audit rows, reaches it, agent steps wait for the next
  day. The pass records once per day that it stopped for the cap.
- A step waiting for a cap keeps a pending action whose wait reason says which cap. The first
  time its wait reason becomes a cap, the pass writes one `skipped` row with the step and the cap;
  later passes that leave it waiting for the same cap write nothing.
- An agent step that fails is retried at most 3 times, 5 minutes apart; then its action is
  cancelled and the step goes to a person.
- Only one pass runs at a time: a pass takes a lease (15 minutes) first and gives up when another
  pass holds it. It renews the lease before each agent call, so a long pass keeps it. If another
  pass has taken the lease over, the pass stops: before a call, it records the step as `skipped`
  and leaves it to the other pass; after a call, the result is not applied (as for a hold) and the
  action stays pending for the other pass.

**Record.** A pass that does nothing writes nothing. Otherwise each action taken, opened, held,
closed, skipped (in shadow, or left waiting for a cap) or failed is one `pmo_audit` row, agent `orchestrator`,
`trigger = orchestrator`, no `actor_user_id`, subject the step's subject, with the step, the
reason and the policy digest in its signals. An agent run it starts also writes that agent's own
row, with `trigger = orchestrator`. An error on one subject is recorded and the pass carries on.

## Decision inbox

Code: `apps/api/app/inbox.py`, routes `GET /api/v1/inbox` and `GET /api/v1/inbox/count`
(`project:read`), page **Inbox** in the web. It is not an agent and calls no model: it shows
the decisions the orchestrator has left waiting on a person, and decides nothing itself.

**What it lists.** The signed-in person's open inbox items (a `person` step, a held window action,
an agent step whose retries are used up) and pending window actions, oldest first, paged. An item
waits on a role; where its project names someone for that role (its sponsor or project manager),
only that person sees it. A draft request goes to the project manager who raised it, or to any
project manager when someone in another role raised it. The ethics reviewer and admin are never
named on a project, so they see their role's items. An admin or auditor decides nothing, so their
inbox is always empty and the page says so.

**A decided item leaves at once.** Before listing, each item's subject is read again through the
orchestrator's own rules (`subject_steps`, the same rules as `next_steps`); an item whose step is
no longer needed is left out. The next pass closes it, as before. An item also follows its step's
`who`: it counts only for the role the live step now waits on, so when that changes (a risk
re-escalated to another role) the old role stops seeing it at once and the new role sees the step.
The next pass closes the old item ("the step now waits on another role") and opens one for the
new role.

**The case.** Each item shows its step's plain reason and, when it went to a person instead of an
agent, why ("no agent does this yet", "the risk_agent is switched off", "held by <name>: <reason>",
"the intake_agent failed after 3 retries"), in the words its audit row uses. Then the facts the
decision rests on, read from the subject now (a gate's checks, a risk's score and band, a
proposal's checker flags, a change's effect, a draft's gaps), and a one-line recommendation
written by code from those facts: one function per step, in `RECOMMENDERS`. A proposal whose
project has no plan shows "checker: not run", and its recommendation says to read it closely
because the checker hasn't run; it never says "no flags" without a check.

**Deciding.** Each item opens the existing form for its step inside the inbox (the gate decision,
the risk's accept, open and reject, the proposal section, the change requests), which calls the
existing route with its own checks; a 403 or 409 shows as it does elsewhere. Every decision,
a proposal's included, refreshes the list and the count at once. A window action shows
"happens at HH:MM unless you hold it", and only the step's role gets the Hold button, which calls
the orchestrator's hold route. The menu's count refreshes every 15 seconds while the tab is
visible, and at once when it becomes visible again.

## Portfolio board

Code: `apps/api/app/board.py`, route `GET /api/v1/board` (`project:read`), page **Board** in the
web. Like the inbox it is not an agent, calls no model and decides nothing: every card links to
the request's or project's page, where a person acts.

**Columns.** Requests (draft and submitted requests, and any project still at `intake`), Approval
gate (a submitted request whose approval gate checks are all met), Planning, Go-ahead gate (a
planning project whose next steps include its gate, which the orchestrator gives only when every
go-ahead check is met), Delivery, Closure, Closed. An approved request is shown as the project
its approval made. Declined and withdrawn requests and cancelled projects are hidden unless
`show_stopped=true`; then they sit in their stage's column, marked stopped, and count in no
value, risk or decision total.

**What a card waits on.** The orchestrator's `next_steps` for the request, or for the project and
its risks, proposals and change requests, read on each request: "Agent drafting the plan" (an
agent step), "Agent will submit the proposal at 14:20 UTC unless held" (a window step; the time
appears once a pass has started the window), "Waiting on the sponsor: go-ahead gate" (a person
step). An agent step a person held, or whose retries are used up, has an open inbox item and
waits on a person. A card a person holds has a solid gold edge; one an agent holds a dashed teal
edge. A step the simulated client takes is labelled simulated.

**Money and the summary.** A plan total is the estimate lines plus contingency, computed in code
as on the plan page, against the brief's top budget (a request shows its own top budget). The
summary bar counts each column and adds up plan totals in planning (both planning columns) and in
delivery, open risks in every band above the lowest (Medium and High), and the steps waiting on a
person. Filters: client, project manager, waiting on a person, waiting on an agent. A card waiting
on both a person and an agent is person-held, and the waiting filter follows who holds the card,
so it shows under "waiting on a person" only. The page refreshes every 15 seconds and briefly
highlights a card that changed column or waiting state; a response asked for before the latest
request is dropped, so an old filter's board never comes back.
