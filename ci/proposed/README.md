# ci/proposed

Agents cannot edit `.github/workflows/` or `policies/`. When a task needs a new or changed
workflow or policy file, the agent writes it here instead and says so in its summary; a person
reviews it and applies it by hand.

Nothing in this folder runs automatically.

## How to apply a proposal

1. Read the file and the summary that came with it.
2. Copy it to its real place (`.github/workflows/ci.yml`, `policies/tiers.yaml`, ...) on a branch
   named `non-phase-work-<topic>`, and delete the copy from this folder in the same change.
3. Open a pull request and merge it with a merge commit.
4. If a CI job was added or renamed, update the `main` ruleset's required checks in the same
   sitting: they are matched by job name, and a pull request would otherwise wait on a check that
   never reports.

## Pending

- **`policies/gates.yaml`** and **`policies/autonomy.yaml`** (item 8.4), to be applied together in
  one pull request straight after the item merges, with **`policies/README.md`**. Until they are
  applied the loader refuses the live files (fail closed, as the approver asked), so every route
  that reads the gates or autonomy policy answers 503; tests read the drafts here.
  `gates.yaml` adds the required `ethics_review` section: the gates with an ethics review seat
  (`approval`, `go_ahead`) and the triggers that make AI work high-impact (`readiness_not_green`,
  `needs_judgement_risk`, `high_impact_flag`); every gate is unchanged. `autonomy.yaml` (built on
  the applied 8.3 file) adds the step `ethics_review` (`agent`, `ethics_reviewer_agent`, who
  `ethics_reviewer`, fixed in code) and the agent `ethics_reviewer_agent` (enabled, owned by the
  sponsor, with its purpose). `README.md` adds the ethics review section to the table and says
  the ethics reviewer agent is owned by the sponsor.

## Applied

- **`policies/autonomy.yaml`** and **`policies/README.md`** (item 8.3), applied together in one
  pull request straight after the item merged, unchanged. `autonomy.yaml` gives every agent a
  `purpose` and an `owner` (`project_manager` for every agent) and says in its header how to edit
  the agents section; no step or `enabled` value changes. `README.md` is new: what each policy
  file decides, and how to edit the agents. The same pull request makes `purpose` and `owner`
  required in `parse_autonomy` (`app/policy.py`), with tests, as the approver asked.
- **`policies/gates.yaml`** and **`policies/autonomy.yaml`** (item 7.7), applied together in one
  pull request straight after the item merged, unchanged. `gates.yaml` adds the close-out gate
  (closure to closed, for projects, decided by `sponsor`) with four code checks
  (`closure_report_reviewed`, `benefits_measured_or_owned`, `lesson_recorded`, `no_open_risks`)
  and one person criterion (`record_complete`); passing it sets the project to `closed` and
  freezes its closure report. The other gates are unchanged. `autonomy.yaml` adds the step
  `draft_closure_report` (`agent`, `closure_agent`, who `project_manager`) and
  `agents.closure_agent.enabled: true`. The close-out gate routes, the orchestrator, the Inbox and
  the board answer again.
- **`policies/gates.yaml`** and **`policies/autonomy.yaml`** (item 7.6), applied together in one
  pull request straight after the item merged, unchanged. `gates.yaml` adds the acceptance gate
  (delivery to closure, for projects, decided by `sponsor`) with four code checks
  (`deliverables_accepted`, `milestones_reached`, `no_waiting_changes`, `escalations_settled`)
  and two person criteria (`scope_met`, `client_in_good_standing`); the approval and go-ahead
  gates are unchanged. `autonomy.yaml` adds the step `client_acceptance` (`agent`,
  `simulated_client`, who `project_manager`; a simulated client only) and
  `agents.simulated_client.acceptance_answer: accepted`. The acceptance gate routes, the
  orchestrator, the Inbox and the board answer again, and tests now read the applied files.
- **`policies/reporting.yaml`** and **`policies/autonomy.yaml`** (item 7.5), applied together
  in one pull request, since the loader needs both. `reporting.yaml` gains a `flags` section, the
  limits in working days at which the orchestrator raises a status report in the Inbox: overdue to
  the project manager 10 working days after a period's due day, to the sponsor too after 15, and
  unread to the sponsor 5 working days after publishing (kept as drafted). Both overdue limits
  count from the due day, so weekly, fortnightly and monthly plans are treated alike. Its comment
  on withdrawn reports was corrected: a report published and then withdrawn still counts as
  published, while a draft withdrawn before publishing leaves the period overdue.
  `autonomy.yaml` gains three person steps, `report_overdue_pm` (who `project_manager`),
  `report_overdue_sponsor` and `report_unread` (who `sponsor`); the code refuses any other mode or
  `who`. The Inbox, the board, orchestrator passes and status report create and refresh answer
  again, and tests now read the applied files.
- **`policies/autonomy.yaml`** (item 7.4): two steps and one agent switch added.
  `draft_status_report` is `agent` (`status_report_agent`, who `project_manager`): once a report
  is due and its period has no report, the orchestrator creates the period's draft and the agent
  drafts its text, once per period, filling only empty sections. `publish_status_report` is
  `person` (`project_manager`, who holds `report:publish`) and a floor step enforced in code: the
  reviewed draft goes to the project manager's inbox and only a person publishes it.
  `agents.status_report_agent.enabled: true`. Applied unchanged, minutes after 7.4 merged; the
  live loader and the orchestrator answer again, and tests now read the applied file.
- **`policies/reporting.yaml`** (item 7.3): the limits that rate a status report green, amber or
  red. Schedule: amber when a milestone is more than 0 working days late against its baseline
  target, red above 5 (drafted as 10; 5 is as far as a project manager may move a milestone
  alone). Cost: spending ahead of time, amber above 5 points, red above 15. Scope: the
  baseline's move from baseline 1, amber above 5%, red above 10%. Risk: amber at 1 open High or
  3 open Medium risks (drafted as 1 Medium, which would make nearly every project amber), red at
  2 open High risks. Creating and refreshing a status report now answer instead of returning
  503. Tests keep their fixture copy, so applying it changes no test.

- **`policies/autonomy.yaml`** (item 6.8): one line added, `answer: accepted` under
  `agents.simulated_client`: what the simulated client answers a sent proposal (`accepted`, or
  `declined` for a demo). The loader refuses any other value and used `accepted` while the key
  was missing, so behaviour is unchanged; the choice is now visible in the policy.
- **`policies/autonomy.yaml`** (item 6.1): for each of the 15 steps in a project's life, whether
  an agent does it (`agent`), an agent does it after a 15-minute window the project manager may
  hold (`window`), or a person does it (`person`), plus an off switch per agent. Starting values:
  drafting steps and the simulated client's answer `agent`; `score_risk`, `open_low_risk` and
  `submit_proposal` `window`; every other step `person`. The five person-only steps are enforced
  in code, and each step's `who` must hold the permission its decision needs. `accept_risk` names
  `project_manager`, but a risk's band still decides who may accept it, so a Medium or High risk
  goes to the sponsor. No agent may decide a change (`decide_change_pm`) until a later item adds
  one. Applied with its header corrected (the loader is in `app/policy.py`); `GET /api/v1/autonomy`
  now answers instead of returning 503.
- **`policies/changes.yaml`** (item 5.5): who decides a change request, by its size against the
  current baseline. The project manager decides a change that adds at most 5% to the baseline
  total, moves no milestone later by more than 5 working days and changes no scope; everything
  else goes to `sponsor`. Applied with one comment corrected (the percentage is compared
  unrounded, as the code does). The change request routes now answer instead of returning 503.

- **`policies/gates.yaml`** (item 5.4): adds the go-ahead gate (planning to delivery, for
  projects, decided by `sponsor`) with its six automatic checks and two person criteria; the
  approval gate is unchanged. `GET` and `POST /api/v1/projects/{id}/gate` now answer instead of
  returning 503, and the tests load the applied file.
- **`policies/gates.yaml`** (item 4.4): the approval gate (intake to planning, for project
  requests, decided by `sponsor`) with its four automatic checks and two person criteria, moved
  over the live placeholder unchanged. `GET` and `POST /api/v1/requests/{id}/gate` now answer
  instead of returning 503, and the tests load the applied file.
- **`policies/risk-library.yaml`** (item 3.2): the starter risk library, moved from
  `ci/proposed/policies/risk-library.yaml` unchanged. The library routes now answer instead of
  returning 503.
- **`ci.yml`** (item 2.4): applied over `.github/workflows/ci.yml` and the copy here deleted. It
  adds `API (security tests)`, a required check in the `main` ruleset. `API (migrations on MySQL)`
  keeps its name and now also runs `pytest -m mysql --require-mysql` (the last-admin and
  parallel-login-failure races, on its throwaway MySQL service, via `TEST_MYSQL_URL`); a skipped
  MySQL test fails that step. `Dependency audit` (`pip-audit`, `npm audit --omit=dev`) is
  report-only, so it is **not** a required check yet. The workflow still needs no secrets.
- **`CLAUDE.md` standards note** (item 1.6): the standards map bullet was added to `CLAUDE.md`.
- **`policies/`** (item 1.4): the first real `tiers.yaml`, `risk.yaml`, `gates.yaml` and
  `approvers.yaml`, moved from `ci/proposed/policies/`. `apps/api/app/policy.py` validates them
  strictly and has no defaults in code, so a bad or missing file raises `PolicyError`. To change a
  policy, an agent writes the new version here and a person applies it over the existing file.
- **`ci.yml`** (item 1.1): applied as `.github/workflows/ci.yml` and the copy here deleted. Its
  three jobs are `API (lint + tests)`, `API (migrations on MySQL)` and `Web (tests + build)`, and
  are required checks in the `main` ruleset. The MySQL job uses a throwaway `mysql:8.4` service
  container with an empty root password, so the workflow needs no secrets. To change CI, an agent
  writes the new version here and a person applies it over the existing file.
- **`ci.yml`** (item 1.2): applied over `.github/workflows/ci.yml` as a commit on the item's own
  branch, so its pull request was tested against the CI it was built for (a separate pull request
  would have failed: `main` had no `app.dbcheck` yet). Settings lost their `PMO_` prefix; the
  MySQL job sets `APP_ENV=test` (no JWT secret needed) and adds `python -m app.dbcheck` and
  `alembic check`. Job names are unchanged, so the required checks needed no update.
- Bootstrap (by hand, with Claude): `implement.yml`, `review.yml`, the issue template and
  `CLAUDE.md`, ported from the earlier agentic rebuild with its hardcoded values turned into
  repository variables. They replace the workflow part of item 1.7.

## Repository variables the workflows read

All optional; defaults in brackets. Change them in Settings, Secrets and variables, Actions,
Variables.

| Variable | Meaning |
| --- | --- |
| `DAILY_CAP_USD` [10] | Runs and reviews stop for the day when recorded cost reaches this |
| `IMPLEMENT_MODEL` [claude-opus-5-5] | Model for builds |
| `SONNET_MODEL` [claude-sonnet-5] | Model when an issue has the `model:sonnet` label |
| `REVIEW_MODEL` [claude-opus-5-5] | Model for reviews |
| `PLAN_TIERS` [T2 T3] | Forecast tiers that get a plan first (`/approve-plan`) |
| `TURNS_T0` .. `TURNS_T3` [20 40 60 80] | Turn limits by tier |
| `TURNS_PER_POINT` [15], `TURNS_MAX` [150], `PLAN_TURNS` [25] | Turn rules |

## First run (dry-run checklist)

1. Make sure the labels and the `P1 Foundation` milestone exist, and that the app is installed
   on this repository with its secrets set.
2. Create a throwaway issue titled `0.1 Dry run` with a one-line spec ("add a line to the
   README"), label it `forecast:T1`, `points:1` and `agent-ready`.
3. Watch Actions: the implementer runs, opens a pull request, and the reviewer comments.
4. Close the pull request and the issue unmerged.
