"""Demo data: `python -m app.seed [--reset]` and `python -m app.seed users [--password-file PATH]`.

The demo portfolio (item 6.9) starts busy, so the board, the inbox and the orchestrator have work
from the first minute. Three invented client companies (all simulated: their contacts are on
`.example`) and "Delivery Playbook Refresh", an internal project with no client, hold a card in
every board column, each in a state the orchestrator has a next step for:

- a draft request with no value case (the intake agent drafts one);
- a submitted request whose value case and readiness check are confirmed (its approval gate);
- a project in planning with an empty plan (the planner agent drafts it);
- one with a complete plan and no proposal (the orchestrator drafts the proposal);
- one with a sent proposal (the simulated client answers it);
- one whose client accepted its proposal, with every go-ahead check met (its go-ahead gate);
- one in delivery with baseline 1 and a small pending change request, raised by the second
  project manager, which the project's own project manager decides;
- and one project in closure and one closed.

The second half of a project's life is seeded too (item 7.8), so reports, acceptance and closure
can be shown without anyone typing them in first:

- the project in delivery has two milestones reached (one a few working days late), deliverables
  in each status up to ready for acceptance, three spend entries and two published status reports
  for past periods (the second amber on schedule). Its draft for the current period is due now
  and empty, so the orchestrator has the status report agent draft it on its first pass. One of
  its deliverables waits on an offer to its simulated client, so the simulated client's answer
  comes on the first pass too. Its history is placed relative to the day the seed runs
  (`delivery_start`): its third weekly report always falls due on the latest Friday on or before
  today, so no period is overdue and nothing waits on a period that hasn't ended;
- the project in closure has every deliverable accepted, both milestones reached, a reviewed
  closure report with one benefit measured and one with an owner and date to measure it, and two
  recorded lessons: every close-out check is met and only the sponsor's own tick is left;
- the closed project has a frozen closure report, its benefit measured and three recorded
  lessons, two of them offered to the risk agent for new projects.

Both projects that finished came from an approved request with a value case, and each passed the
approval, go-ahead and acceptance gates (and, for the closed one, the close-out gate when the
gates file has it), decided by the demo sponsor. Every figure in a seeded report is read from the
seeded records by the same code as any report's, and the checker finds nothing in their text.
Text written as the agent's is labelled so and reviewed by the project manager, as are the
agent's lessons; the agents didn't run, so no agent audit row is made, and the seed's own audit
row counts what it labelled.

Each original project keeps a few scored risks, AI and ordinary, so every priority band appears;
each risk's score and band come from the risk policy, as for any risk. Every person, company,
email address and website is made up and uses the reserved `.example` domain. The people the
data names (who raised a request, owns a milestone, decided a gate) are the demo users below.

Seeding is deterministic and idempotent: each seeded client, project, request and risk has a fixed
`seed_key`, and running the seed again sets those rows back to the values below without adding
duplicates. A seeded project or request gets its plan, proposal, gate decision, baseline, change
request, value case and readiness check, and its delivery and closure history, when it is first
made; one that already exists keeps what it has. Each seeded risk gets one audit row when it is
created or set back, none when it is unchanged. Dates are fixed, except the project in delivery's
history, which moves with today (above), so seeding twice on one day gives the same data.

`--reset` restores exactly the state above. It first deletes the seeded projects and requests with
everything hung on them, whoever added it (risks, plans, proposals, gate decisions, baselines,
change requests, spend, acceptance rounds, status reports, closure reports, benefits and lessons,
and a project made from a seeded request), then every orchestrator action and inbox item, then
the seeded clients nothing else uses; rows on anything people made are never touched, except
that a person's risk drawn from a seeded lesson loses that link, since the lesson is gone. The
audit table stays append-only: nothing in it is updated or deleted, and every run adds one row
saying what it seeded and, on a reset, what it cleared. The seeded history rows (item 8.6) are
audit rows too, so a reset never rewrites them: it appends a fresh set dated from its own today
and naming the ids it just made, each row tagged with the run (`seed_run`), and records the run
in `pmo_seed_runs` (item 9.1). Older sets stay in the audit; the Agents page and the decision log
show the latest only. The demo users the data
needs are made if missing (with a random password nobody is shown) and set active with their
roles, except the demo ethics reviewer, who is left inactive (`INACTIVE_ROLES`); their
passwords are left alone.

The internal "PragMattie Sync" project is not seeded: it is imported from its own record
(`python -m app.imports.pragmattie_sync`, item 8.5). The import marks it `imported` and leaves
`seed_key` empty, so `--reset` leaves it alone. Every seed run deletes the placeholder an older
seed made under the seed key `project-pragmattie-sync`, with everything hung on it.

`users` creates or restores the demo users, one per role plus a second project manager, on
`.example` addresses. Every run gives each of them a new random password, sets the role, display
name and active flag back to their seed values (the demo ethics reviewer inactive, and the printed
list says why) and clears any lockout. The passwords exist only in memory: the database holds
argon2id hashes, the audit row holds the roles and a count, and nothing is logged. After the
commit they are printed once to the terminal, or with `--password-file` written to a git-ignored
file only. Because public CI logs would show them, printing is refused when `CI` is set. Every
refusal happens before the database is touched, so a refused run rotates nothing.
"""

import argparse
import os
import secrets
import shutil
import subprocess
import sys
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_UP, Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import delete, exists, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import closure as closure_rules
from app import delivery, ethics
from app import policy as policies
from app import reports as report_rules
from app.audit import SEED_RUN, current_seed_run, next_attempt, record_decision
from app.authz import Role
from app.baselines import freeze
from app.changes import compute_effect
from app.gates import PROJECT_CHECKS, REQUEST_CHECKS
from app.imports.pragmattie_sync.importer import ImportFailed
from app.models import (
    AuditDecision,
    ChangeRequest,
    Client,
    ClosureBenefit,
    ClosureReport,
    DeliverableAcceptance,
    EthicsReview,
    GateDecision,
    InboxItem,
    Lesson,
    OrchestratorAction,
    PlanDeliverable,
    PlanEstimateLine,
    PlanMilestone,
    Project,
    ProjectAssumption,
    ProjectBaseline,
    ProjectBrief,
    ProjectPlan,
    ProjectProposal,
    ProjectRequest,
    ProjectSpend,
    ProjectStakeholder,
    ProposalEvent,
    ProposalVersion,
    ReadinessAction,
    ReadinessCheck,
    Risk,
    SeedRun,
    StatusReport,
    StatusReportRead,
    User,
    ValueCase,
    ValueCaseBenefit,
)
from app.models.closure import CLOSURE_SECTIONS, RECORDED
from app.models.delivery import ACCEPTED_ANSWER, ANSWER, OFFER
from app.models.ethics import ANSWER as ETHICS_ANSWER
from app.models.ethics import CHANGED, NO_OBJECTION, OBJECTIONS
from app.models.ethics import REVIEW as ETHICS_REVIEW
from app.models.ethics import SIMULATED as SIMULATED_REVIEWER
from app.models.plan import ACCEPTED
from app.models.proposal import SIMULATED
from app.models.report import PUBLISHED, SECTIONS
from app.plans import milestones_of, new_plan
from app.policy import (
    ChangesPolicy,
    GatesPolicy,
    PolicyError,
    RiskPolicy,
    get_changes,
    get_policies,
)
from app.projects import decision_rights
from app.proposals import contributors, new_proposal, values_of
from app.risks import apply_score, record_risk_change, risk_policy, snapshot
from app.schemas.change import ChangeSet
from app.security import hash_password
from app.simulated_client import LABEL as SIMULATED_LABEL

SEEDED_AT = datetime(2026, 10, 1, 9, 0, 0)

# The demo users. Each role has one, keyed by the role's name; the second project manager raises
# the seeded change request, which the project's own project manager then decides. The demo
# follows the first project manager, who owns every project but the yard pilot (item 11.3).
DEMO_DOMAIN = "pragmattie.example"
PM = "project_manager"
SECOND_PM = "project_manager_2"
SPONSOR = "sponsor"

# The demo users' invented personal names, by key (item 11.3); the role is shown after each.
DEMO_NAMES: dict[str, str] = {
    "admin": "Jordan Ellery",
    "sponsor": "Priya Calloway",
    PM: "Alex Morgan",
    SECOND_PM: "Sam Reyes",
    "ethics_reviewer": "Noor Halvorsen",
    "auditor": "Casey Whitlock",
}

CLIENTS: tuple[dict[str, Any], ...] = (
    {
        "seed_key": "client-quillmere",
        "name": "Quillmere Freight Cooperative",
        "industry": "Logistics",
        "website": "https://quillmere-freight.example",
        "contact_name": "Odessa Brightwater",
        "contact_email": "odessa.brightwater@quillmere-freight.example",
    },
    {
        "seed_key": "client-brackenfold",
        "name": "Brackenfold Community Health",
        "industry": "Healthcare",
        "website": "https://brackenfold-health.example",
        "contact_name": "Ignatius Fernhollow",
        "contact_email": "ignatius.fernhollow@brackenfold-health.example",
    },
    {
        "seed_key": "client-larchwick",
        "name": "Larchwick Mutual Savings",
        "industry": "Financial services",
        "website": "https://larchwick-mutual.example",
        "contact_name": "Perpetua Hollingmoor",
        "contact_email": "perpetua.hollingmoor@larchwick-mutual.example",
    },
)

# `client` names a client's seed_key (None marks the internal project), and `pm` a demo user's
# key: the project's project manager is that user.
PROJECTS: tuple[dict[str, Any], ...] = (
    {
        # In delivery, with baseline 1 and a pending change request.
        "seed_key": "project-quillmere-routing",
        "client": "client-quillmere",
        "name": "Depot Routing Modernisation",
        "stage": "delivery",
        "sponsor": "Odessa Brightwater",
        "sponsor_email": "odessa.brightwater@quillmere-freight.example",
        "pm": PM,
        "status": "at_risk",
    },
    {
        # In planning: the plan is complete and there is no proposal yet.
        "seed_key": "project-brackenfold-intake",
        "client": "client-brackenfold",
        "name": "Patient Intake Redesign",
        "stage": "planning",
        "sponsor": "Ignatius Fernhollow",
        "sponsor_email": "ignatius.fernhollow@brackenfold-health.example",
        "pm": PM,
        "status": "on_track",
    },
    {
        # In planning: the client accepted the proposal and every go-ahead check is met.
        "seed_key": "project-larchwick-onboarding",
        "client": "client-larchwick",
        "name": "Member Onboarding Portal",
        "stage": "planning",
        "sponsor": "Perpetua Hollingmoor",
        "sponsor_email": "perpetua.hollingmoor@larchwick-mutual.example",
        "pm": PM,
        "status": "on_track",
    },
    {
        # In planning with an empty plan (its scope comes from the brief).
        "seed_key": "project-playbook-refresh",
        "client": None,
        "name": "Delivery Playbook Refresh",
        "stage": "planning",
        "sponsor": "Rosalind Ashcombe",
        "sponsor_email": "rosalind.ashcombe@pragmattie.example",
        "pm": PM,
        "status": "on_track",
    },
    {
        # In planning: the proposal was sent to the (simulated) client and has no answer.
        "seed_key": "project-brackenfold-rota",
        "client": "client-brackenfold",
        "name": "Clinic Rota Assistant",
        "stage": "planning",
        "sponsor": "Ignatius Fernhollow",
        "sponsor_email": "ignatius.fernhollow@brackenfold-health.example",
        "pm": PM,
        "status": "on_track",
    },
    {
        # In closure: every close-out check is met, so only the sponsor's tick is left.
        "seed_key": "project-quillmere-yard",
        "client": "client-quillmere",
        "name": "Yard Camera Pilot",
        "stage": "closure",
        "sponsor": "Odessa Brightwater",
        "sponsor_email": "odessa.brightwater@quillmere-freight.example",
        "pm": SECOND_PM,
        "status": "on_track",
        # Made from its request once the request passed its approval gate.
        "created_at": datetime(2026, 4, 23, 9, 0),
    },
    {
        # Closed, with a frozen closure report and lessons for the risk agent.
        "seed_key": "project-larchwick-statements",
        "client": "client-larchwick",
        "name": "Statement Archive Move",
        "stage": "closed",
        "sponsor": "Perpetua Hollingmoor",
        "sponsor_email": "perpetua.hollingmoor@larchwick-mutual.example",
        "pm": PM,
        "status": "complete",
        "created_at": datetime(2025, 11, 20, 9, 0),
    },
)

# The brief of each project in planning or delivery, by project seed_key. Money is a decimal.
BRIEFS: dict[str, dict[str, Any]] = {
    "project-quillmere-routing": {
        "purpose": "Plan depot routes from the day's orders instead of a fixed weekly plan.",
        "objectives": "Cut empty running by a tenth and plan a depot's day in under ten minutes.",
        "scope_in": "Route planning for the four northern depots and the drivers' route view.",
        "scope_out": "Vehicle tracking hardware and payroll.",
        "wanted_by": date(2027, 6, 30),
        "budget_low": Decimal("100000.00"),
        "budget_high": Decimal("120000.00"),
    },
    "project-brackenfold-intake": {
        "purpose": "Make the clinic's intake form quicker for patients and safer for nurses.",
        "objectives": "Halve the time to complete intake and keep a nurse's review of every case.",
        "scope_in": "The online intake form, intake suggestions for nurses and the nurse's queue.",
        "scope_out": "Appointment booking and clinical records.",
        "wanted_by": date(2027, 5, 31),
        "budget_low": Decimal("70000.00"),
        "budget_high": Decimal("90000.00"),
    },
    "project-larchwick-onboarding": {
        "purpose": "Let new members open a savings account online without visiting a branch.",
        "objectives": "Open nine in ten new accounts online within a day of applying.",
        "scope_in": "The online application, the identity check and an onboarding helper.",
        "scope_out": "Loans, mortgages and changes to existing accounts.",
        "wanted_by": date(2027, 4, 30),
        "budget_low": Decimal("80000.00"),
        "budget_high": Decimal("95000.00"),
    },
    "project-playbook-refresh": {
        "purpose": "Bring the practice's delivery playbook up to date with how teams work now.",
        "objectives": "Give every new project one current checklist for each stage.",
        "scope_in": "The playbook's stage checklists, templates and onboarding notes.",
        "scope_out": "Client work and pricing.",
        "wanted_by": date(2027, 3, 31),
        "budget_low": Decimal("30000.00"),
        "budget_high": Decimal("45000.00"),
    },
    "project-brackenfold-rota": {
        "purpose": "Draft the clinic's weekly rota from leave and skills, for a manager to check.",
        "objectives": "Publish each rota two weeks ahead with every shift covered.",
        "scope_in": "Rota drafts, the manager's review screen and the published rota.",
        "scope_out": "Pay and time recording.",
        "wanted_by": date(2027, 4, 30),
        "budget_low": Decimal("40000.00"),
        "budget_high": Decimal("55000.00"),
    },
    "project-quillmere-yard": {
        "purpose": "Try yard cameras that warn staff of unsafe moves and speed up gate check-in.",
        "objectives": "Halve recorded yard incidents and cut the time a lorry waits at the gate.",
        "scope_in": "Cameras and alerts in one depot yard, and a report of what the pilot found.",
        "scope_out": "Other depots and the gate barrier system.",
        "wanted_by": date(2026, 9, 30),
        "budget_low": Decimal("45000.00"),
        "budget_high": Decimal("60000.00"),
    },
    "project-larchwick-statements": {
        "purpose": "Move members' old statements to a cheaper archive and retire the old one.",
        "objectives": "Keep every statement findable and cut the archive's running cost.",
        "scope_in": "Copying the statement archive, checking the copy and retiring the old one.",
        "scope_out": "Current statements and members' online banking.",
        "wanted_by": date(2026, 5, 29),
        "budget_low": Decimal("50000.00"),
        "budget_high": Decimal("60000.00"),
    },
}

# The complete plan of each project that has one, by project seed_key. A milestone is (name,
# target date, owner's demo user key, description); a deliverable is (name, its milestone's
# position); an estimate line is (description, category, amount). Scope comes from the brief.
# The project in delivery gives each target as days after its go-ahead (`delivery_start`, a
# Monday), so its history is always current: the first target is that week's Thursday.
PLANS: dict[str, dict[str, Any]] = {
    "project-quillmere-routing": {
        "contingency_pct": 10,
        "report_period": "weekly",
        "report_due_day": 5,
        "milestones": (
            (
                "Route data ready",
                timedelta(days=3),
                PM,
                "Depot and order data loaded and checked.",
            ),
            (
                "Route planner tested",
                timedelta(days=10),
                PM,
                "The planner passes its tests on real orders.",
            ),
            ("Pilot depot live", timedelta(days=60), PM, "One depot plans its routes daily."),
            ("All four depots live", timedelta(days=186), PM, "Every northern depot uses it."),
        ),
        "deliverables": (
            ("Depot data feed", 0),
            ("Route planner", 1),
            ("Pilot depot training", 2),
            ("Drivers' route view", 3),
        ),
        "lines": (
            ("Delivery team", "people", Decimal("62000.00")),
            ("Routing service licence", "software", Decimal("18000.00")),
            ("Depot training", "services", Decimal("20000.00")),
        ),
    },
    "project-brackenfold-intake": {
        "contingency_pct": 10,
        "report_period": "fortnightly",
        "report_due_day": 3,
        "milestones": (
            ("Intake rules agreed", date(2027, 1, 15), PM, "Nurses sign off the rules."),
            ("Form pilot", date(2027, 3, 12), PM, "One clinic uses the new form."),
            ("Suggestions live", date(2027, 5, 14), PM, "Nurses see suggestions."),
        ),
        "deliverables": (
            ("Intake rule book", 0),
            ("Online intake form", 1),
            ("Nurse's queue with suggestions", 2),
        ),
        "lines": (
            ("Design and build team", "people", Decimal("48000.00")),
            ("Form hosting", "software", Decimal("12000.00")),
            ("Fairness review", "services", Decimal("6000.00")),
        ),
    },
    "project-larchwick-onboarding": {
        "contingency_pct": 10,
        "report_period": "weekly",
        "report_due_day": 4,
        "milestones": (
            ("Product sheets ready", date(2027, 1, 22), PM, "Helper answers from these."),
            (
                "Identity check linked",
                date(2027, 3, 5),
                PM,
                "The branch check works online.",
            ),
            ("Portal open", date(2027, 4, 23), PM, "Members apply online."),
        ),
        "deliverables": (
            ("Checked product sheets", 0),
            ("Online identity check", 1),
            ("Application portal and helper", 2),
        ),
        "lines": (
            ("Build team", "people", Decimal("52000.00")),
            ("Portal hosting", "software", Decimal("15000.00")),
            ("Compliance review", "services", Decimal("9000.00")),
        ),
    },
    "project-brackenfold-rota": {
        "contingency_pct": 10,
        "report_period": "monthly",
        "report_due_day": 10,
        "milestones": (
            ("Rota rules captured", date(2027, 1, 29), PM, "Leave, skills and cover rules."),
            ("First drafted rota", date(2027, 3, 19), PM, "A manager checks a real draft."),
        ),
        "deliverables": (
            ("Rota rule set", 0),
            ("Rota drafts and review screen", 1),
        ),
        "lines": (
            ("Build team", "people", Decimal("30000.00")),
            ("Scheduling service", "software", Decimal("8000.00")),
            ("Manager training", "services", Decimal("4000.00")),
        ),
    },
    "project-quillmere-yard": {
        "contingency_pct": 10,
        "report_period": "monthly",
        "report_due_day": 10,
        "milestones": (
            (
                "Cameras fitted",
                date(2026, 6, 19),
                SECOND_PM,
                "Cameras and alerts work in the pilot yard.",
            ),
            (
                "Pilot findings agreed",
                date(2026, 8, 28),
                SECOND_PM,
                "Quillmere agrees what the pilot found.",
            ),
        ),
        "deliverables": (
            ("Yard cameras and alerts", 0),
            ("Pilot findings report", 1),
        ),
        "lines": (
            ("Pilot team", "people", Decimal("30000.00")),
            ("Camera hire", "services", Decimal("12000.00")),
            ("Image review service", "software", Decimal("8000.00")),
        ),
    },
    "project-larchwick-statements": {
        "contingency_pct": 10,
        "report_period": "monthly",
        "report_due_day": 10,
        "milestones": (
            (
                "Archive copied",
                date(2026, 2, 27),
                PM,
                "Every statement is in the new archive and checked.",
            ),
            ("Old archive retired", date(2026, 4, 24), PM, "The old archive is switched off."),
        ),
        "deliverables": (
            ("Migrated statement archive", 0),
            ("Old archive retirement checklist", 1),
        ),
        "lines": (
            ("Migration team", "people", Decimal("38000.00")),
            ("Archive storage", "software", Decimal("9000.00")),
            ("Records review", "services", Decimal("5000.00")),
        ),
    },
}

# The proposal of each project that has one, by project seed_key. `status` is how far it got:
# `sent` (waiting for the client) or `accepted` (by the simulated client). `day` places its history.
PROPOSALS: dict[str, dict[str, Any]] = {
    "project-quillmere-routing": {
        "status": "accepted",
        "day": 0,
        "summary": "We will plan Quillmere's northern depot routes each day from live orders.",
        "assumptions": "Quillmere provides the depot data feed by the first milestone.",
        "terms": "Invoiced monthly against milestones; prices exclude tax.",
    },
    "project-larchwick-onboarding": {
        "status": "accepted",
        "day": 10,
        "summary": "We will build Larchwick's online onboarding, with a helper that answers only "
        "from the product sheets.",
        "assumptions": "Larchwick's compliance committee names one member to approve changes.",
        "terms": "Invoiced monthly against milestones; prices exclude tax.",
    },
    "project-brackenfold-rota": {
        "status": "sent",
        "day": 20,
        "summary": "We will draft Brackenfold's weekly rotas for a manager to check and publish.",
        "assumptions": "Brackenfold shares leave and skills records before the first milestone.",
        "terms": "Invoiced monthly against milestones; prices exclude tax.",
    },
    "project-quillmere-yard": {
        "status": "accepted",
        "day": -150,
        "summary": "We will pilot cameras in one Quillmere yard and report what they find.",
        "assumptions": "Quillmere's yard team helps tune the alerts in the first weeks.",
        "terms": "Invoiced monthly against milestones; prices exclude tax.",
    },
    "project-larchwick-statements": {
        "status": "accepted",
        "day": -300,
        "summary": "We will move Larchwick's old statements to a cheaper archive and retire the "
        "old one.",
        "assumptions": "Larchwick's records team reviews the copy before the old archive goes.",
        "terms": "Invoiced monthly against milestones; prices exclude tax.",
    },
}

# Each gate a seeded request or project passed, decided by the demo sponsor: the reason, and the
# note on each criterion a person ticks.
GATE_TEXT: dict[str, tuple[str, str]] = {
    "approval": (
        "The value case and readiness check are confirmed, and readiness is green.",
        "Worth doing, and the data is good enough",
    ),
    "go_ahead": (
        "The plan is complete, inside the budget, and the client accepted the proposal.",
        "Agreed with the delivery team and the client",
    ),
    "acceptance": (
        "Every deliverable is accepted and every milestone is reached.",
        "Confirmed with the client",
    ),
    "close_out": (
        "The closure report is reviewed, every benefit measured or owned and lessons recorded.",
        "Checked against the records",
    ),
}

# The project in delivery: it passed its go-ahead gate on `delivery_start`. The change request
# pending on it was raised by the second project manager `day` days later, and is small enough
# for the project's own project manager to decide.
DELIVERY_PROJECT = "project-quillmere-routing"
CHANGE: dict[str, Any] = {
    "project": DELIVERY_PROJECT,
    "raised_by": SECOND_PM,
    "day": 2,
    "title": "Move the pilot three days for the depot's stock count",
    "reason": "The pilot depot runs its yearly stock count in the pilot week, so drivers can't be "
    "trained then; the trainer's extra days cost a little more.",
    # The pilot milestone, from its Friday to the next Wednesday (days after the go-ahead).
    "move": (2, timedelta(days=65)),
    "add_lines": (("Extra trainer days", "services", Decimal("2500.00")),),
}

READY = "ready_for_acceptance"

# The project in delivery's history, in days after its go-ahead (a Monday). Its weekly periods
# end on Thursdays: the first holds days -3 to 3, the second 4 to 10 and the third, due now,
# 11 to 17.
ROUTING: dict[str, Any] = {
    # (milestone position, day reached, note): the first three working days late.
    "reached": (
        (0, 8, "Reached late: the carrier's data feed came after the agreed day."),
        (1, 10, None),
    ),
    # Each deliverable's status now, by position. Each report below has the statuses that were
    # true at its period's end, set in step with the periods as milestones and spend are.
    "statuses": (READY, READY, "in_progress", "not_started"),
    # (day, spend to date, note); the newest entry is the project's figure.
    "spend": (
        (3, Decimal("4400.00"), "Team time and the routing licence to the end of week one"),
        (10, Decimal("9350.00"), "Team time and the routing licence to the end of week two"),
        (17, Decimal("14300.00"), "Team time and the routing licence to the end of week three"),
    ),
    # The deliverable offered to the simulated client (position), and the day it was offered.
    "offer": (0, 15),
    # The first two periods' reports, published on their due days. The status report agent
    # drafted the sections in `agent`, and the project manager reviewed them.
    "reports": (
        {
            "statuses": ("in_progress", "in_progress", "not_started", "not_started"),
            "agent": ("summary",),
            "sections": {
                "summary": "Delivery started on the agreed baseline. Depot and order data are "
                "loading; the carrier's late feed is the main threat, shared with the carrier "
                "under its contract.",
                "done": "Loaded the depots' order history and agreed the route data checks with "
                "Quillmere.",
                "next": "Finish the route data checks and test the route planner on real orders.",
                "issues": "The carrier has not yet dated its new export, so the feed may be late.",
                "decisions": "None this period.",
            },
        },
        {
            "statuses": (READY, "in_progress", "not_started", "not_started"),
            "agent": ("summary", "next"),
            "sections": {
                "summary": "Route data ready was reached a few working days after its target "
                "because the carrier's feed came late, so schedule is amber. The route planner "
                "passed its tests on time.",
                "done": "Checked and loaded the depot data feed, now ready for acceptance, and "
                "tested the route planner on the pilot depot's orders.",
                "next": "Offer the depot data feed for acceptance, finish the route planner's last "
                "fixes and prepare the pilot depot's training.",
                "issues": "The pilot week clashes with the depot's stock count, so a change "
                "request to move the pilot is waiting.",
                "decisions": "None: the change is small enough for the project manager to decide.",
            },
        },
    ),
}

# The projects that finished delivery, by seed_key: when each passed its go-ahead, acceptance and
# (when the gates file has it) close-out gates; each milestone's day reached; each deliverable's
# offer and the client's acceptance, as the project manager recorded them; spend; the closure
# report's text (the closure agent drafted the sections in `agent`, and the project manager
# reviewed them); each value case benefit as measured at close, by position; and the lessons,
# each recorded by the project manager (an agent's after it suggested it).
FINISHED: dict[str, dict[str, Any]] = {
    "project-quillmere-yard": {
        "go_ahead": datetime(2026, 5, 11, 9, 0),
        "reached": (
            (0, date(2026, 6, 17), "Fitted early: the cameras were delivered ahead of time."),
            (1, date(2026, 8, 28), None),
        ),
        # (deliverable position, day offered, day the client accepted)
        "accepted": (
            (0, date(2026, 6, 22), date(2026, 6, 26)),
            (1, date(2026, 8, 28), date(2026, 9, 4)),
        ),
        "spend": (
            (date(2026, 6, 30), Decimal("21000.00"), "Pilot team and camera hire to June"),
            (date(2026, 9, 4), Decimal("46750.00"), "Final: every invoice received"),
        ),
        "acceptance_gate": datetime(2026, 9, 7, 10, 0),
        "closure_report": datetime(2026, 9, 30, 15, 0),
        "agent": ("delivered",),
        "sections": {
            "delivered": "Both deliverables in the final baseline were accepted by Quillmere, and "
            "both milestones were reached, the first ahead of its baseline 1 target.",
            "value_case": "Recorded yard incidents have already fallen below the value case's "
            "target. Gate check-in time can't be measured until the winter timetable runs, so "
            "its owner measures it later.",
            "remaining": "Measure gate check-in time by the date set for it, and hand the camera "
            "alerts over to Quillmere's yard team.",
        },
        "benefits": (
            {"value_now": "2 a month", "value_now_on": date(2026, 9, 30)},
            {"measure_owner": SECOND_PM, "measure_by": date(2027, 3, 31)},
        ),
        "lessons": (
            {
                "source": "agent",
                "category": "ai",
                "what_happened": "Low winter sun and night glare set off false alerts in the "
                "pilot's first weeks.",
                "do_again": None,
                "do_differently": "Test camera alerts at night and in low sun before go-live.",
                "suggest_as_risk": True,
            },
            {
                "source": "person",
                "category": "people",
                "what_happened": "Yard staff trusted the alerts once they had helped tune them.",
                "do_again": "Involve the people who act on alerts in tuning them.",
                "do_differently": None,
                "suggest_as_risk": False,
            },
        ),
        "close_out": None,
    },
    "project-larchwick-statements": {
        "go_ahead": datetime(2025, 12, 15, 9, 0),
        # A change request the project manager rejected (item 8.6): the copy finished late
        # anyway, a few working days after its baseline 1 target.
        "change": {
            "raised_by": SECOND_PM,
            "title": "Move the archive copy a week for the oldest statements",
            "reason": "Older statements need reformatting before the new archive can read them.",
            "move": (0, date(2026, 3, 6)),
            "status": "rejected",
            "submitted_at": datetime(2026, 2, 16, 10, 0),
            "decided_at": datetime(2026, 2, 17, 11, 0),
            "decision_reason": "Keep the date: the team reformats the oldest statements while the "
            "rest are copied.",
        },
        "reached": (
            (0, date(2026, 3, 4), "Late: older statements needed reformatting."),
            (1, date(2026, 4, 24), None),
        ),
        "accepted": (
            (0, date(2026, 3, 5), date(2026, 3, 11)),
            (1, date(2026, 4, 24), date(2026, 4, 30)),
        ),
        "spend": (
            (date(2026, 2, 27), Decimal("31200.00"), "Migration team and storage to February"),
            (date(2026, 5, 15), Decimal("55900.00"), "Final: every invoice received"),
        ),
        "acceptance_gate": datetime(2026, 5, 4, 10, 0),
        "closure_report": datetime(2026, 5, 22, 15, 0),
        "agent": ("delivered",),
        "sections": {
            "delivered": "The statement archive was copied and the old archive retired. Both "
            "deliverables were accepted by Larchwick; the copy finished a few working days "
            "after its baseline 1 target, and the project closed under its final baseline.",
            "value_case": "The archive's yearly running cost is already below the value case's "
            "target.",
            "remaining": "Nothing remains: the old archive is retired and its contract has ended.",
        },
        "benefits": ({"value_now": "12,500 a year", "value_now_on": date(2026, 5, 20)},),
        "lessons": (
            {
                "source": "person",
                "category": "schedule",
                "what_happened": "Copying the archive took longer than planned because older "
                "statements needed reformatting.",
                "do_again": None,
                "do_differently": "Sample the oldest records for format problems before planning "
                "a copy.",
                "suggest_as_risk": True,
            },
            {
                "source": "agent",
                "category": "risk",
                "what_happened": "A records review before the old archive was retired found "
                "statements the copy had skipped.",
                "do_again": "Count the records independently before retiring an old system.",
                "do_differently": None,
                "suggest_as_risk": True,
            },
            {
                "source": "person",
                "category": "people",
                "what_happened": "Branch staff answered members' questions with confidence "
                "because they saw the new archive early.",
                "do_again": "Show branch staff a new system before members use it.",
                "do_differently": None,
                "suggest_as_risk": False,
            },
        ),
        "close_out": datetime(2026, 5, 29, 16, 0),
    },
}

# The seeded requests. `requested_by` is a demo user's key. A `value_case` and `readiness` are
# written and confirmed by that person.
REQUESTS: tuple[dict[str, Any], ...] = (
    {
        # A draft with no value case yet.
        "seed_key": "request-brackenfold-referrals",
        "client": "client-brackenfold",
        "title": "Referral Letter Triage",
        "asked_for": "Sort incoming referral letters by urgency for the duty nurse.",
        "problem": "Referral letters wait in one pile, so urgent ones can sit for a day.",
        "outcome": "Urgent referrals reach a nurse within the hour.",
        "budget_low": Decimal("25000.00"),
        "budget_high": Decimal("35000.00"),
        "wanted_by": date(2027, 6, 30),
        "uses_ai": True,
        "known_risks": "Letters hold medical details.",
        "requested_by": SECOND_PM,
        "status": "draft",
    },
    {
        # Submitted, with its value case and readiness check confirmed: ready for its gate.
        "seed_key": "request-larchwick-queues",
        "client": "client-larchwick",
        "title": "Branch Queue Insights",
        "asked_for": "Forecast branch queues by hour so staff rotas follow demand.",
        "problem": "Branches are short-staffed at lunchtime and idle mid-morning.",
        "outcome": "Members wait under ten minutes at the busiest hour.",
        "budget_low": Decimal("30000.00"),
        "budget_high": Decimal("40000.00"),
        "wanted_by": date(2027, 7, 30),
        "uses_ai": True,
        "known_risks": "Footfall data is patchy for two branches.",
        "requested_by": PM,
        "status": "submitted",
        "value_case": {
            "cost_low": Decimal("30000.00"),
            "cost_high": Decimal("38000.00"),
            "cost_method": "Six weeks of a two-person team plus forecasting service fees.",
            "strategic_fit": "Supports the society's aim to cut branch waiting times.",
            "cost_of_not_doing": "Members keep queuing at lunchtime and complaints grow.",
            "benefits": (
                {
                    "description": "Shorter waits at the busiest hour",
                    "measure": "Median wait at 12:00 to 13:00, from the queue system",
                    "current_value": "18 minutes",
                    "target": "Under 10 minutes",
                    "target_date": date(2027, 10, 29),
                },
            ),
        },
        "readiness": {
            "problem": "Lunchtime queues are measured and members complain about them.",
            "approach": "Forecasting from past footfall suits the pattern; a person sets rotas.",
            "data": "Two years of hourly footfall for every branch but two, which have gaps.",
        },
        # Yellow data makes it high-impact AI work (item 8.4): its approval gate waits on an
        # ethics review, which the simulated ethics reviewer takes on the first orchestrator pass.
        "ratings": {"data": "yellow"},
        "actions": (
            (
                "data",
                "Fill the two branches' footfall gaps from their door counters.",
                PM,
                date(2027, 1, 29),
            ),
        ),
    },
    {
        # Approved at its approval gate and made into the project now in closure. `at` is when
        # its value case and readiness check were confirmed.
        "seed_key": "request-quillmere-yard",
        "client": "client-quillmere",
        "project": "project-quillmere-yard",
        "title": "Yard Camera Pilot",
        "asked_for": "Pilot cameras that warn yard staff of unsafe moves and log gate arrivals.",
        "problem": "Yard near-misses go unrecorded and lorries queue at the gate.",
        "outcome": "Fewer yard incidents and a quicker gate check-in.",
        "budget_low": Decimal("45000.00"),
        "budget_high": Decimal("60000.00"),
        "wanted_by": date(2026, 9, 30),
        "uses_ai": True,
        "known_risks": "Camera alerts may be wrong at night.",
        "requested_by": SECOND_PM,
        "status": "approved",
        # Its requester flagged it high-impact before its ethics review (items 8.4 and 9.6).
        "high_impact": True,
        "created_at": datetime(2026, 4, 13, 9, 0),
        "at": datetime(2026, 4, 20, 10, 0),
        "value_case": {
            "cost_low": Decimal("45000.00"),
            "cost_high": Decimal("55000.00"),
            "cost_method": "Four months of a small pilot team, plus camera hire.",
            "strategic_fit": "Supports Quillmere's aim of safer, quicker yards.",
            "cost_of_not_doing": "Near-misses stay unrecorded until one becomes an accident.",
            "benefits": (
                {
                    "description": "Fewer yard incidents",
                    "measure": "Recorded yard incidents a month",
                    "current_value": "6 a month",
                    "target": "Under 3 a month",
                    "target_date": date(2026, 12, 31),
                },
                {
                    "description": "Quicker gate check-in",
                    "measure": "Median gate check-in time in the winter timetable",
                    "current_value": "9 minutes",
                    "target": "Under 5 minutes",
                    "target_date": date(2027, 3, 31),
                },
            ),
        },
        "readiness": {
            "problem": "Yard incidents are logged by hand and the gate queue is timed weekly.",
            "approach": "Camera alerts suit spotting moves; a person decides what to do.",
            "data": "Day footage from the pilot yard is labelled; night footage is still thin.",
        },
        "ratings": {"data": "yellow"},
        "actions": (
            (
                "data",
                "Label a month of the pilot yard's night footage before the alerts go live.",
                SECOND_PM,
                date(2026, 5, 29),
            ),
        ),
        "gate_reason": "The value case and readiness check are confirmed; data readiness is "
        "yellow with a dated action, and the ethics review has no objection open.",
        # Its round at the approval gate (item 8.4), before the gate passed: the simulated
        # ethics reviewer's review with one objection, the requester's answer and the clear
        # re-review. The project it became had a clear review at its go-ahead gate too.
        "ethics": {
            "objection": {
                "point": "Night alerts trained on thin night footage may wrongly flag yard staff.",
                "change": "Label night footage and have a person check every night alert at first.",
            },
            "answer": "Night footage will be labelled before go-live, and the yard supervisor "
            "checks every night alert for the pilot's first month.",
        },
    },
    {
        # Approved at its approval gate and made into the project now closed.
        "seed_key": "request-larchwick-statements",
        "client": "client-larchwick",
        "project": "project-larchwick-statements",
        "title": "Statement Archive Move",
        "asked_for": "Move members' old statements to a cheaper archive and retire the old one.",
        "problem": "The old statement archive costs more each year and its supplier is leaving.",
        "outcome": "Every old statement findable in a cheaper archive.",
        "budget_low": Decimal("50000.00"),
        "budget_high": Decimal("60000.00"),
        "wanted_by": date(2026, 5, 29),
        "uses_ai": False,
        "known_risks": "Some old statements may be in formats the new archive can't read.",
        "requested_by": PM,
        "status": "approved",
        "created_at": datetime(2025, 11, 10, 9, 0),
        "at": datetime(2025, 11, 17, 10, 0),
        "value_case": {
            "cost_low": Decimal("50000.00"),
            "cost_high": Decimal("58000.00"),
            "cost_method": "Five months of a migration team, plus archive storage.",
            "strategic_fit": "Supports the society's aim to cut running costs.",
            "cost_of_not_doing": "Archive costs keep rising and the supplier's exit forces a "
            "rushed move.",
            "benefits": (
                {
                    "description": "Lower archive running cost",
                    "measure": "Yearly archive running cost",
                    "current_value": "40,000 a year",
                    "target": "Under 15,000 a year",
                    "target_date": date(2026, 12, 31),
                },
            ),
        },
        "readiness": {
            "problem": "The archive's cost and the supplier's exit date are both known.",
            "approach": "A straight copy with checks; no AI is used.",
            "data": "The archive's index lists every statement and its format.",
        },
    },
)


# A few scored risks per project, AI and ordinary, so every priority band appears. `project`
# names a project's seed_key. Bands follow from the risk policy; the comments show today's.
RISKS: tuple[dict[str, Any], ...] = (
    {
        "seed_key": "risk-quillmere-carrier-feed",
        "project": "project-quillmere-routing",
        "kind": "threat",
        "category": "project",
        "title": "The carrier's depot data feed arrives late",
        "cause": "The carrier is rebuilding its export and has not dated the new feed.",
        "effect": "Route testing waits and the depot go-live slips.",
        "objectives": ["schedule", "cost"],
        "probability": 4,
        "impact": 4,  # 16, High
        "response": "share",
        "response_plan": "Agree a dated feed in the carrier contract, with a fee for lateness.",
    },
    {
        "seed_key": "risk-quillmere-route-drift",
        "project": "project-quillmere-routing",
        "kind": "threat",
        "category": "ai",
        "title": "Suggested routes get worse as traffic patterns change",
        "cause": "The routing model was checked against last year's traffic.",
        "effect": "Drivers get longer routes and stop trusting the suggestions.",
        "objectives": ["quality"],
        "probability": 3,
        "impact": 3,  # 9, Medium
        "response": "reduce",
        "response_plan": "Compare suggested and driven routes monthly; retrain when they part.",
    },
    {
        "seed_key": "risk-quillmere-model-spend",
        "project": "project-quillmere-routing",
        "kind": "threat",
        "category": "ai",
        "title": "Route planning calls cost more than budgeted",
        "cause": "Each re-plan sends the whole depot's stops to the model.",
        "effect": "Monthly running cost goes over the agreed figure.",
        "objectives": ["cost"],
        "probability": 2,
        "impact": 2,  # 4, Low
        "response": "reduce",
        "response_plan": "Cap calls per depot per day in code and send only changed stops.",
    },
    {
        "seed_key": "risk-brackenfold-unfair-triage",
        "project": "project-brackenfold-intake",
        "kind": "threat",
        "category": "ai",
        "title": "Intake suggestions rank some patients unfairly",
        "cause": "Past intake notes under-record needs for some groups of patients.",
        "effect": "Some patients wait longer and the clinic's trust suffers.",
        "objectives": ["quality"],
        "probability": 3,
        "impact": 5,  # 15, High
        "response": "reduce",
        "response_plan": "Check suggestions by patient group before launch; keep a nurse's review.",
    },
    {
        "seed_key": "risk-brackenfold-patient-data",
        "project": "project-brackenfold-intake",
        "kind": "threat",
        "category": "ai",
        "title": "Patient details reach the model's logs",
        "cause": "Free-text intake answers can hold names and medical details.",
        "effect": "Private health information is exposed outside the clinic.",
        "objectives": ["quality", "cost"],
        "probability": 2,
        "impact": 5,  # 10, Medium
        "response": "avoid",
        "response_plan": "Strip personal details before any text reaches the model; log no text.",
    },
    {
        "seed_key": "risk-brackenfold-clinical-lead",
        "project": "project-brackenfold-intake",
        "kind": "threat",
        "category": "project",
        "title": "The clinical lead is called back to the wards",
        "cause": "Only one clinician knows the current intake rules in detail.",
        "effect": "Design questions wait until a cover clinician is found.",
        "objectives": ["schedule"],
        "probability": 2,
        "impact": 3,  # 6, Low
        "response": "reduce",
        "response_plan": "Name a second clinician now and record intake rules as they are agreed.",
    },
    {
        "seed_key": "risk-larchwick-wrong-answers",
        "project": "project-larchwick-onboarding",
        "kind": "threat",
        "category": "ai",
        "title": "The onboarding helper gives members wrong account terms",
        "cause": "The helper answers from general text when the product sheet says nothing.",
        "effect": "Members open accounts on terms the society does not offer.",
        "objectives": ["quality"],
        "probability": 3,
        "impact": 4,  # 12, Medium
        "response": "reduce",
        "response_plan": "Answer only from the product sheets and hand other questions to staff.",
    },
    {
        "seed_key": "risk-larchwick-slow-sign-off",
        "project": "project-larchwick-onboarding",
        "kind": "threat",
        "category": "project",
        "title": "Compliance sign-off takes weeks",
        "cause": "The compliance committee meets once a month.",
        "effect": "Each design change waits for the next meeting.",
        "objectives": ["schedule"],
        "probability": 4,
        "impact": 2,  # 8, Medium
        "response": "reduce",
        "response_plan": "Agree with the committee which changes one named member can approve.",
    },
    {
        "seed_key": "risk-larchwick-reuse-id-check",
        "project": "project-larchwick-onboarding",
        "kind": "opportunity",
        "category": "project",
        "title": "Reuse the branch identity check online",
        "cause": "The branches already use an identity check that works remotely.",
        "effect": "Onboarding needs less new work and finishes sooner.",
        "objectives": ["schedule", "cost"],
        "probability": 3,
        "impact": 2,  # 6, Low
        "response": "pursue",
        "response_plan": "Ask the branch systems team for the check's interface in the first week.",
    },
    # Two risks with decisions behind them (item 8.6; their audit rows are in `HISTORY`).
    {
        # Re-scored into High by the project manager, so escalated to the sponsor, who accepted
        # it: an accepted risk is no longer open, so the escalation has settled.
        "seed_key": "risk-quillmere-driver-hours",
        "project": "project-quillmere-routing",
        "kind": "threat",
        "category": "project",
        "title": "Longer routes push drivers close to their legal hours",
        "cause": "Some new routes join two short rounds into one long one.",
        "effect": "A driver stops short of the last drops and those deliveries slip a day.",
        "objectives": ["schedule"],
        "probability": 4,
        "impact": 4,  # 16, High
        "response": "accept",
        "response_plan": "Planners check hours on every long route before it is published.",
        "status": "accepted",
        "review_date": date(2027, 1, 29),
    },
    {
        # Suggested by the risk agent and rejected by the project manager.
        "seed_key": "risk-quillmere-depot-signal",
        "project": "project-quillmere-routing",
        "kind": "threat",
        "category": "ai",
        "title": "Drivers lose the route view where the depot has no signal",
        "cause": "The route view loads each stop from the routing service.",
        "effect": "Drivers in the yard can't see their next stops.",
        "objectives": ["quality"],
        "probability": 2,
        "impact": 2,  # 4, Low
        "response": "reduce",
        "response_plan": "Keep the day's route on the device once it has loaded.",
        "status": "rejected",
        "source": "agent",
    },
)


# --- The demo users the data names


def demo_users() -> tuple[dict[str, str], ...]:
    """One demo user per role, keyed by the role's name, plus the second project manager.
    Derived from the roles, so a new role gets a user too. Each has an invented personal name
    with the role kept visible (item 11.3)."""

    def name(key: str, role: str) -> str:
        title = role.replace("_", " ").title()
        person = DEMO_NAMES.get(key)
        return f"{person} ({title})" if person else f"Demo {title}"

    users = [
        {
            "key": role.value,
            "role": role.value,
            "email": f"demo.{role.value.replace('_', '.')}@{DEMO_DOMAIN}",
            "display_name": name(role.value, role.value),
        }
        for role in Role
    ]
    users.append(
        {
            "key": SECOND_PM,
            "role": Role.PROJECT_MANAGER.value,
            "email": f"demo.project.manager.2@{DEMO_DOMAIN}",
            "display_name": name(SECOND_PM, Role.PROJECT_MANAGER.value),
        }
    )
    return tuple(users)


# No ethics reviewer is on staff in the demo, so the simulated ethics reviewer takes the seat,
# which it does only while no ethics reviewer is active (item 8.4). `seed --reset` and
# `seed users` both leave the demo ethics reviewer inactive, whichever runs last.
INACTIVE_ROLES = {
    Role.ETHICS_REVIEWER.value: (
        "the simulated ethics reviewer takes the ethics review seat only while no ethics "
        "reviewer is active, so the demo's yellow request gets its simulated review"
    ),
}


def seeded_active(role: str) -> bool:
    """Whether the seed leaves a demo user with this role active."""
    return role not in INACTIVE_ROLES


def demo_people(db: Session) -> dict[str, User]:
    """The demo users by key, each with its seed role and name, and active unless its role is in
    `INACTIVE_ROLES`. One that is missing is made with a random password nobody is shown
    (`seed users` hands out ones to sign in with); an existing one keeps its password."""
    people = {}
    for values in demo_users():
        user = db.scalar(select(User).where(User.email == values["email"]))
        if user is None:
            password_hash = hash_password(secrets.token_urlsafe(PASSWORD_BYTES))
            user = User(email=values["email"], password_hash=password_hash)
            db.add(user)
        user.display_name = values["display_name"]
        user.role = values["role"]
        user.is_active = seeded_active(values["role"])
        people[values["key"]] = user
    db.flush()
    return people


# --- Clearing


@dataclass
class Cleared:
    clients: int = 0
    projects: int = 0
    requests: int = 0
    orchestrator_actions: int = 0
    inbox_items: int = 0


def _ids(db: Session, stmt) -> list[int]:
    # Read the ids first: MySQL can't delete from a table that its own subquery reads.
    return list(db.scalars(stmt))


def _clear_delivery(db: Session, ids: list[int]) -> None:
    """Delete the projects' delivery and closure records."""
    reports = _ids(db, select(StatusReport.id).where(StatusReport.project_id.in_(ids)))
    if reports:
        db.execute(delete(StatusReportRead).where(StatusReportRead.report_id.in_(reports)))
        # A correction names the report it replaces; MySQL checks that link row by row.
        db.execute(
            update(StatusReport).where(StatusReport.id.in_(reports)).values(replaces_id=None)
        )
        db.execute(delete(StatusReport).where(StatusReport.id.in_(reports)))
    # Spend and acceptance rounds are append-only, so the session refuses to change them; they
    # go here, on the plain connection, only because the project they belong to goes too. A
    # spend correction names the entry it corrects, so that link is cleared first (for MySQL).
    connection = db.connection()
    spend, acceptances = ProjectSpend.__table__, DeliverableAcceptance.__table__
    connection.execute(update(spend).where(spend.c.project_id.in_(ids)).values(supersedes_id=None))
    for table in (spend, acceptances):
        connection.execute(delete(table).where(table.c.project_id.in_(ids)))
    lessons = _ids(db, select(Lesson.id).where(Lesson.project_id.in_(ids)))
    if lessons:
        # A risk on someone else's project may have come from one of these lessons.
        db.execute(
            update(Risk).where(Risk.source_lesson_id.in_(lessons)).values(source_lesson_id=None)
        )
        db.execute(delete(Lesson).where(Lesson.id.in_(lessons)))
    for model in (ClosureBenefit, ClosureReport):
        db.execute(delete(model).where(model.project_id.in_(ids)))


def _clear_ethics(db: Session, subject_type: str, ids: list[int]) -> None:
    """Delete the subjects' ethics review rows (item 8.4). They are append-only and go only
    because their subject goes; an answer names the review it answers, so that link is cleared
    first (for MySQL)."""
    mine = (EthicsReview.subject_type == subject_type, EthicsReview.subject_id.in_(ids))
    db.execute(update(EthicsReview).where(*mine).values(review_id=None))
    db.execute(delete(EthicsReview).where(*mine))


def _clear_projects(db: Session, ids: list[int]) -> None:
    """Delete everything hung on the projects, children before the rows they point at."""
    _clear_delivery(db, ids)
    _clear_ethics(db, "project", ids)
    proposals = _ids(db, select(ProjectProposal.id).where(ProjectProposal.project_id.in_(ids)))
    if proposals:
        db.execute(delete(ProposalEvent).where(ProposalEvent.proposal_id.in_(proposals)))
        db.execute(delete(ProposalVersion).where(ProposalVersion.proposal_id.in_(proposals)))
        db.execute(delete(ProjectProposal).where(ProjectProposal.id.in_(proposals)))
    # A baseline points at the gate decision or change request that made it.
    db.execute(delete(ProjectBaseline).where(ProjectBaseline.project_id.in_(ids)))
    db.execute(delete(ChangeRequest).where(ChangeRequest.project_id.in_(ids)))
    db.execute(
        delete(GateDecision).where(
            GateDecision.subject_type == "project", GateDecision.subject_id.in_(ids)
        )
    )
    db.execute(delete(Risk).where(Risk.project_id.in_(ids)))
    plans = _ids(db, select(ProjectPlan.id).where(ProjectPlan.project_id.in_(ids)))
    if plans:
        # A deliverable points at its milestone.
        for model in (PlanDeliverable, PlanEstimateLine, PlanMilestone):
            db.execute(delete(model).where(model.plan_id.in_(plans)))
        db.execute(delete(ProjectPlan).where(ProjectPlan.id.in_(plans)))
    for model in (ProjectBrief, ProjectStakeholder, ProjectAssumption):
        db.execute(delete(model).where(model.project_id.in_(ids)))


def _clear_requests(db: Session, ids: list[int]) -> None:
    _clear_ethics(db, "request", ids)
    value_cases = _ids(db, select(ValueCase.id).where(ValueCase.request_id.in_(ids)))
    if value_cases:
        db.execute(delete(ValueCaseBenefit).where(ValueCaseBenefit.value_case_id.in_(value_cases)))
        db.execute(delete(ValueCase).where(ValueCase.id.in_(value_cases)))
    checks = _ids(db, select(ReadinessCheck.id).where(ReadinessCheck.request_id.in_(ids)))
    if checks:
        db.execute(delete(ReadinessAction).where(ReadinessAction.check_id.in_(checks)))
        db.execute(delete(ReadinessCheck).where(ReadinessCheck.id.in_(checks)))
    db.execute(
        delete(GateDecision).where(
            GateDecision.subject_type == "request", GateDecision.subject_id.in_(ids)
        )
    )
    db.execute(delete(ProjectRequest).where(ProjectRequest.id.in_(ids)))


# Seed keys of projects the seed no longer makes; every run deletes them (item 8.5).
RETIRED_PROJECTS = ("project-pragmattie-sync",)


def clear_retired(db: Session) -> int:
    """Delete the retired seeded projects with everything hung on them; how many there were."""
    ids = _ids(db, select(Project.id).where(Project.seed_key.in_(RETIRED_PROJECTS)))
    if ids:
        _clear_projects(db, ids)
        db.execute(delete(Project).where(Project.id.in_(ids)))
    return len(ids)


def clear_seeded(db: Session) -> Cleared:
    """Delete the seeded requests and projects (and a project made from a seeded request) with
    everything hung on them, whoever added it; every orchestrator action and inbox item; and the
    seeded clients that no remaining project or request uses. Rows on anything people made are
    kept, and so are the audit rows. The caller commits."""
    cleared = Cleared()
    cleared.inbox_items = db.execute(delete(InboxItem)).rowcount
    cleared.orchestrator_actions = db.execute(delete(OrchestratorAction)).rowcount
    requests = _ids(db, select(ProjectRequest.id).where(ProjectRequest.seed_key.is_not(None)))
    made_from = select(ProjectRequest.project_id).where(ProjectRequest.id.in_(requests))
    projects = _ids(
        db, select(Project.id).where(or_(Project.seed_key.is_not(None), Project.id.in_(made_from)))
    )
    if projects:
        _clear_projects(db, projects)
    if requests:
        _clear_requests(db, requests)
    if projects:
        db.execute(delete(Project).where(Project.id.in_(projects)))
    in_use = exists().where(Project.client_id == Client.id) | exists().where(
        ProjectRequest.client_id == Client.id
    )
    cleared.clients = db.execute(
        delete(Client).where(Client.seed_key.is_not(None), ~in_use)
    ).rowcount
    cleared.projects, cleared.requests = len(projects), len(requests)
    return cleared


# --- Seeding


@dataclass
class SeedResult:
    clients: int
    projects: int
    requests: int
    risks: int
    cleared: Cleared = field(default_factory=Cleared)
    # What the reset did with PragMattie Sync's import (item 8.5); None without a reset.
    imported: str | None = None


def _upsert[T: (Client, Project, ProjectRequest)](
    db: Session, model: type[T], values: dict[str, Any]
) -> tuple[T, bool]:
    """The seeded row, set to `values`, and whether it is new. It was made at `SEEDED_AT` unless
    `values` give its `created_at`."""
    row = db.scalar(select(model).where(model.seed_key == values["seed_key"]))
    new = row is None
    if new:
        row = model()
        db.add(row)
    for key, value in values.items():
        setattr(row, key, value)
    row.created_at = values.get("created_at", SEEDED_AT)
    return row, new


def _seed_risk(db: Session, policy: RiskPolicy, values: dict[str, Any], project_id: int) -> None:
    """Create or restore one seeded risk, scored from the policy, with one audit row when it is
    new or was changed (no actor: the seed command acts for whoever runs it)."""
    risk = db.scalar(select(Risk).where(Risk.seed_key == values["seed_key"]))
    before = None if risk is None else snapshot(risk)
    if risk is None:
        risk = Risk()
        db.add(risk)
    for key, value in values.items():
        setattr(risk, key, value)
    risk.project_id = project_id
    risk.status = values.get("status", "open")
    risk.source = values.get("source", "person")
    risk.review_date = values.get("review_date")
    risk.needs_judgement = False
    risk.show_in_proposal = False
    risk.owner_user_id = None
    risk.created_at = SEEDED_AT
    apply_score(risk, policy)
    db.flush()
    if before is None:
        record_risk_change(db, risk, action="create", before=None, actor_user_id=None)
    elif snapshot(risk) != before:
        record_risk_change(db, risk, action="seed", before=before, actor_user_id=None)


def _ensure_plan(db: Session, project: Project) -> ProjectPlan:
    """The project's plan. A project without one gets an empty plan, scope prefilled from its
    brief if it has one, as for any new project (item 5.1)."""
    plan = db.scalar(select(ProjectPlan).where(ProjectPlan.project_id == project.id))
    if plan is None:
        brief = db.scalar(select(ProjectBrief).where(ProjectBrief.project_id == project.id))
        plan = new_plan(project.id, brief)
        db.add(plan)
        db.flush()
    return plan


def _fill_plan(
    db: Session, plan: ProjectPlan, values: dict[str, Any], people: dict, start: date
) -> None:
    """Write a complete plan: milestones, deliverables, estimate lines and reporting. A target
    given as days is that many days after `start`, the day delivery starts."""
    plan.contingency_pct = values["contingency_pct"]
    plan.report_period = values["report_period"]
    plan.report_due_day = values["report_due_day"]
    milestones = []
    for name, target, owner, description in values["milestones"]:
        milestone = PlanMilestone(
            plan_id=plan.id,
            name=name,
            target_date=start + target if isinstance(target, timedelta) else target,
            owner_user_id=people[owner].id,
            description=description,
        )
        milestones.append(milestone)
    db.add_all(milestones)
    db.flush()
    for name, position in values["deliverables"]:
        db.add(PlanDeliverable(plan_id=plan.id, name=name, milestone_id=milestones[position].id))
    for description, category, amount in values["lines"]:
        db.add(
            PlanEstimateLine(
                plan_id=plan.id, description=description, category=category, amount=amount
            )
        )
    db.flush()


def _seed_proposal(
    db: Session, project: Project, plan: ProjectPlan, values: dict[str, Any], people: dict
) -> None:
    """The proposal and its history: written by the project manager, submitted, approved by the
    sponsor, sent by the project manager and, when accepted, answered by the simulated client."""
    pm, sponsor = db.get(User, project.pm_user_id), people[SPONSOR]
    client = db.get(Client, project.client_id)
    at = SEEDED_AT + timedelta(days=values["day"])
    proposal = new_proposal(db, plan, pm.id)
    for name in ("summary", "assumptions", "terms"):
        setattr(proposal, name, values[name])
    proposal.created_at = at
    db.flush()
    copy = ProposalVersion(
        proposal_id=proposal.id,
        number=1,
        content={"project_name": project.name, "client_name": client.name, **values_of(proposal)},
        submitted_by=pm.id,
        # The project manager wrote and submitted it; the sponsor who approves it did not
        # contribute (item 6.10).
        contributors=contributors(proposal, pm.id),
        submitted_at=at + timedelta(hours=2),
    )
    db.add(copy)
    db.flush()
    sent_on = (at + timedelta(days=2)).date()
    events = [
        ProposalEvent(kind="approve", actor_user_id=sponsor.id, created_at=at + timedelta(days=1)),
        ProposalEvent(
            kind="sent",
            actor_user_id=pm.id,
            sent_to=f"{client.contact_name} <{client.contact_email}>",
            sent_on=sent_on,
            means="email",
            created_at=at + timedelta(days=2),
        ),
    ]
    if values["status"] == "accepted":
        answered = at + timedelta(days=3)
        events.append(
            ProposalEvent(
                kind="answer",
                source=SIMULATED,
                answer="accepted",
                answered_on=answered.date(),
                note=f"{SIMULATED_LABEL}: answered automatically in the demo",
                created_at=answered,
            )
        )
    for event in events:
        event.proposal_id, event.version_id = proposal.id, copy.id
    db.add_all(events)
    proposal.status = values["status"]
    proposal.updated_at = events[-1].created_at
    db.flush()


def delivery_start(today: date) -> date:
    """The Monday the project in delivery passed its go-ahead gate: 18 days before the latest
    Friday on or before `today`, so its third weekly report falls due on that Friday."""
    friday = today - timedelta(days=(today.weekday() - 4) % 7)
    return friday - timedelta(days=18)


def _at(day: date, hour: int) -> datetime:
    return datetime.combine(day, time(hour))


def _pass_gate(
    db: Session,
    gates: GatesPolicy,
    gate_id: str,
    subject: Project | ProjectRequest,
    people: dict,
    at: datetime,
    *,
    reason: str | None = None,
) -> GateDecision:
    """The sponsor's pass at the gate, each check as it stands (with the ethics review seat's,
    as the gate route adds it), flushed."""
    from app.api.gates import ETHICS_CHECK, ETHICS_CRITERION, ETHICS_TEXT

    gate = gates.gates[gate_id]
    subject_type = "request" if isinstance(subject, ProjectRequest) else "project"
    checks = REQUEST_CHECKS if subject_type == "request" else PROJECT_CHECKS
    default_reason, note = GATE_TEXT[gate_id]
    reason = reason or default_reason
    criteria = []
    for criterion in gate.criteria:
        result = checks[criterion.check](db, subject) if criterion.check else None
        criteria.append(
            {
                "id": criterion.id,
                "text": criterion.text,
                "kind": "check" if criterion.check else "person",
                "check": criterion.check,
                "met": result.met if result else True,
                "detail": result.detail if result else None,
                "note": None if result else note,
            }
        )
    if ethics.GATE_OF[subject_type] == gate_id:
        found = ethics.criterion(ethics.seat(db, subject_type, subject))
        if found is not None:
            met, detail = found
            criteria.append(
                {
                    "id": ETHICS_CRITERION,
                    "text": ETHICS_TEXT,
                    "kind": "check",
                    "check": ETHICS_CHECK,
                    "met": met,
                    "detail": detail,
                    "note": None,
                }
            )
    decision = GateDecision(
        gate_id=gate.id,
        subject_type=subject_type,
        subject_id=subject.id,
        outcome="pass",
        decided_by=people[SPONSOR].id,
        reason=reason,
        criteria=criteria,
        policy_version=gates.digest,
        created_at=at,
    )
    db.add(decision)
    db.flush()
    return decision


def _seed_go_ahead(
    db: Session,
    project: Project,
    plan: ProjectPlan,
    gates: GatesPolicy,
    people: dict,
    at: datetime,
) -> ProjectBaseline:
    """The sponsor's pass at the go-ahead gate and baseline 1."""
    decision = _pass_gate(db, gates, "go_ahead", project, people, at)
    baseline = freeze(db, plan, decision.id)
    baseline.created_at = at
    return baseline


def _seed_change(
    db: Session,
    project: Project,
    plan: ProjectPlan,
    baseline: ProjectBaseline,
    rules: ChangesPolicy,
    people: dict,
    start: date,
) -> None:
    """The submitted change request, measured against the baseline as the change routes do."""
    position, target = CHANGE["move"]
    milestone = milestones_of(db, plan.id)[position]
    changes = ChangeSet(
        move_milestones=[{"milestone_id": milestone.id, "target_date": start + target}],
        add_lines=[
            {"description": d, "category": c, "amount": f"{a:.2f}"}
            for d, c, a in CHANGE["add_lines"]
        ],
    ).model_dump(mode="json")
    raiser = people[CHANGE["raised_by"]]
    effect, decider = compute_effect(
        baseline.plan,
        changes,
        rules,
        baseline_number=baseline.number,
        has_project_manager=project.pm_user_id is not None,
        raised_by_project_manager=raiser.id == project.pm_user_id,
    )
    at = _at(start + timedelta(days=CHANGE["day"]), 10)
    db.add(
        ChangeRequest(
            project_id=project.id,
            title=CHANGE["title"],
            reason=CHANGE["reason"],
            changes=changes,
            effect=effect,
            decider=decider,
            measured_baseline_number=baseline.number,
            status="submitted",
            raised_by=raiser.id,
            submitted_at=at,
            created_at=at,
            updated_at=at,
        )
    )
    db.flush()


def _seed_decided_change(
    db: Session,
    project: Project,
    plan: ProjectPlan,
    values: dict[str, Any],
    rules: ChangesPolicy,
    people: dict,
) -> None:
    """A change request decided in the past, measured against baseline 1 as the change routes
    do and decided by whoever its effect names (item 8.6)."""
    baseline = report_rules.first_baseline(db, project.id)
    position, target = values["move"]
    milestone = milestones_of(db, plan.id)[position]
    changes = ChangeSet(
        move_milestones=[{"milestone_id": milestone.id, "target_date": target}]
    ).model_dump(mode="json")
    raiser = people[values["raised_by"]]
    effect, decider = compute_effect(
        baseline.plan,
        changes,
        rules,
        baseline_number=baseline.number,
        has_project_manager=project.pm_user_id is not None,
        raised_by_project_manager=raiser.id == project.pm_user_id,
    )
    decided_by = project.pm_user_id if decider == Role.PROJECT_MANAGER else people[SPONSOR].id
    submitted, decided = values["submitted_at"], values["decided_at"]
    db.add(
        ChangeRequest(
            project_id=project.id,
            title=values["title"],
            reason=values["reason"],
            changes=changes,
            effect=effect,
            decider=decider,
            measured_baseline_number=baseline.number,
            status=values["status"],
            raised_by=raiser.id,
            submitted_at=submitted,
            decided_by=decided_by,
            decided_at=decided,
            decision_reason=values["decision_reason"],
            created_at=submitted,
            updated_at=decided,
        )
    )
    db.flush()


def _seed_ethics_round(
    db: Session, subject_type: str, row: Any, values: dict[str, Any], at: datetime
) -> None:
    """A past round at the subject's ethics review seat (item 8.4), by the simulated ethics
    reviewer as the seat stood: with `values`' objection, the review, the answer by whoever
    raised the work and the clear re-review; with none, one clear review. Nothing when the seat
    doesn't apply. Each row holds the subject's inputs as they stand, so the round has ended on
    them and the seat reads clear."""
    db.flush()
    found = ethics.seat(db, subject_type, row)
    if not found.applies:
        return
    objection = values.get("objection")

    def review(pass_number: int, raised: dict[str, str] | None, when: datetime) -> EthicsReview:
        return EthicsReview(
            gate_id=found.gate_id,
            subject_type=subject_type,
            subject_id=row.id,
            kind=ETHICS_REVIEW,
            inputs_hash=found.inputs_hash,
            pass_number=pass_number,
            reviewer=SIMULATED_REVIEWER,
            outcome=OBJECTIONS if raised else NO_OBJECTION,
            objections=[{"key": "o1", **raised}] if raised else [],
            created_at=when,
        )

    first = review(1, objection, at)
    db.add(first)
    db.flush()
    if objection:
        answered_by = row.requested_by if subject_type == ethics.REQUEST else row.pm_user_id
        db.add(
            EthicsReview(
                gate_id=found.gate_id,
                subject_type=subject_type,
                subject_id=row.id,
                kind=ETHICS_ANSWER,
                inputs_hash=found.inputs_hash,
                review_id=first.id,
                objection_key="o1",
                answer=CHANGED,
                text=values["answer"],
                actor_user_id=answered_by,
                created_at=at + timedelta(hours=4),
            )
        )
        db.add(review(2, None, at + timedelta(hours=6)))
    db.flush()


# --- Delivery and closure history (item 7.8)


def _deliverables_of(db: Session, plan: ProjectPlan) -> list[PlanDeliverable]:
    stmt = select(PlanDeliverable).where(PlanDeliverable.plan_id == plan.id)
    return list(db.scalars(stmt.order_by(PlanDeliverable.id)))


def _reach(db: Session, plan: ProjectPlan, reached: list[tuple[int, date, str | None]]) -> None:
    """Mark milestones reached, by position, as the progress route does."""
    milestones = milestones_of(db, plan.id)
    for position, on, note in reached:
        milestone = milestones[position]
        delivery.set_reached(db, milestone, milestone.reached_version, on, note)


def _set_statuses(db: Session, plan: ProjectPlan, statuses: list[str]) -> None:
    """Set each deliverable's status, by position, as the progress route does."""
    for row, status in zip(_deliverables_of(db, plan), statuses, strict=True):
        if row.status != status:
            delivery.set_status(db, row, row.status_version, status)


def _add_spend(
    db: Session, project: Project, entries: list[tuple[date, Decimal, str]], by: User
) -> None:
    for as_of, amount, note in entries:
        db.add(
            ProjectSpend(
                project_id=project.id,
                amount=amount,
                as_of=as_of,
                note=note,
                created_by=by.id,
                created_at=_at(as_of, 17),
            )
        )
    db.flush()


def _offer(
    project: Project, deliverable: PlanDeliverable, on: date, pm: User, client: Client
) -> DeliverableAcceptance:
    """The project manager's record of offering the deliverable to the client (round 1)."""
    return DeliverableAcceptance(
        project_id=project.id,
        deliverable_id=deliverable.id,
        deliverable_name=deliverable.name,
        round=1,
        kind=OFFER,
        offered_to=f"{client.contact_name} <{client.contact_email}>",
        offered_on=on,
        means="email",
        source="person",
        recorded_by=pm.id,
        created_at=_at(on, 14),
    )


def _accepted(
    project: Project, deliverable: PlanDeliverable, on: date, pm: User
) -> DeliverableAcceptance:
    """The project manager's record of the client accepting round 1's offer."""
    return DeliverableAcceptance(
        project_id=project.id,
        deliverable_id=deliverable.id,
        deliverable_name=deliverable.name,
        round=1,
        kind=ANSWER,
        answer=ACCEPTED_ANSWER,
        answered_on=on,
        note="Accepted by email",
        source="person",
        recorded_by=pm.id,
        created_at=_at(on, 15),
    )


def _mark_sections(
    report: StatusReport | ClosureReport,
    names: tuple[str, ...],
    agent: tuple[str, ...],
    pm: User,
    at: datetime,
) -> None:
    """Label who wrote each section: the agent's drafts and the project manager's own text, all
    reviewed by the project manager."""
    for name in names:
        report_rules.mark_section(
            report,
            name,
            source=report_rules.AGENT_SOURCE if name in agent else report_rules.PERSON_SOURCE,
            reviewed_by=pm.id,
            reviewed_at=at.isoformat(),
        )


def _seed_status_reports(
    db: Session, project: Project, plan: ProjectPlan, pm: User
) -> report_rules.Period:
    """The past periods' reports, published on their due days; returns the latest period that
    is due. Figures and ratings come from the records, as for any report: each deliverable's
    status is set to what it was at the period's end before that report's figures are read."""
    policy = policies.get_reporting()
    start = report_rules.first_baseline(db, project.id).created_at.date()
    today = delivery.today()
    found = report_rules.periods(plan.report_period, plan.report_due_day, start, today)
    due = [period for period in found if period.due_on <= today]
    for period, values in zip(due[:-1], ROUTING["reports"], strict=True):
        _set_statuses(db, plan, list(values["statuses"]))
        published = _at(period.due_on, 16)
        report = StatusReport(
            project_id=project.id,
            period_start=period.start,
            period_end=period.end,
            due_on=period.due_on,
            status=PUBLISHED,
            sections=dict(values["sections"]),
            section_sources={},
            created_by=pm.id,
            published_by=pm.id,
            published_at=published,
            created_at=_at(period.due_on, 9),
            updated_at=published,
        )
        _mark_sections(report, SECTIONS, values["agent"], pm, _at(period.due_on, 15))
        next_ = report_rules.next_period(plan.report_period, plan.report_due_day, period)
        report.figures_at = published
        report.figures = report_rules.build_figures(
            db, project.id, plan, period, next_, published.date()
        )
        report.ratings = report_rules.rate(report.figures, policy)
        report_rules.run_check(report)
        db.add(report)
    db.flush()
    return due[-1]


def _seed_delivery(db: Session, project: Project, plan: ProjectPlan, start: date) -> None:
    """The project in delivery's progress, spend, waiting offer and status reports."""
    pm, client = db.get(User, project.pm_user_id), db.get(Client, project.client_id)

    def day(offset: int) -> date:
        return start + timedelta(days=offset)

    _reach(db, plan, [(p, day(d), note) for p, d, note in ROUTING["reached"]])
    _add_spend(db, project, [(day(d), amount, note) for d, amount, note in ROUTING["spend"]], pm)
    current = _seed_status_reports(db, project, plan, pm)
    _set_statuses(db, plan, list(ROUTING["statuses"]))
    position, offered = ROUTING["offer"]
    db.add(_offer(project, _deliverables_of(db, plan)[position], day(offered), pm, client))
    db.flush()
    policy = policies.get_reporting()
    report_rules.new_draft(db, project.id, plan, current, policy, created_by=pm.id)


def _seed_finished(
    db: Session,
    project: Project,
    plan: ProjectPlan,
    values: dict[str, Any],
    gates: GatesPolicy,
    rules: ChangesPolicy,
    people: dict,
) -> None:
    """A finished project's delivery (and a change request decided on the way, when it has
    one), its acceptance gate, benefits measured at close, lessons and closure report: frozen,
    after its close-out gate, when the project is closed."""
    pm, client = db.get(User, project.pm_user_id), db.get(Client, project.client_id)
    if "change" in values:
        _seed_decided_change(db, project, plan, values["change"], rules, people)
    _reach(db, plan, list(values["reached"]))
    deliverables = _deliverables_of(db, plan)
    _set_statuses(db, plan, [READY] * len(deliverables))
    for position, offered, accepted in values["accepted"]:
        deliverable = deliverables[position]
        db.add(_offer(project, deliverable, offered, pm, client))
        db.add(_accepted(project, deliverable, accepted, pm))
    _set_statuses(db, plan, [ACCEPTED] * len(deliverables))
    _add_spend(db, project, list(values["spend"]), pm)
    _pass_gate(db, gates, "acceptance", project, people, values["acceptance_gate"])

    at = values["closure_report"]
    benefits = closure_rules.value_case_benefits(db, project.id)
    for benefit, measured in zip(benefits, values["benefits"], strict=True):
        owner = measured.get("measure_owner")
        db.add(
            ClosureBenefit(
                project_id=project.id,
                benefit_id=benefit.id,
                value_now=measured.get("value_now"),
                value_now_on=measured.get("value_now_on"),
                measure_owner_id=people[owner].id if owner else None,
                measure_by=measured.get("measure_by"),
                updated_by=pm.id,
                created_at=at,
                updated_at=at,
            )
        )
    for lesson in values["lessons"]:
        # An agent's lesson was suggested with no person, then recorded by the project manager.
        db.add(
            Lesson(
                project_id=project.id,
                **lesson,
                status=RECORDED,
                created_by=None if lesson["source"] == "agent" else pm.id,
                reviewed_by=pm.id,
                reviewed_at=at,
                created_at=at,
                updated_at=at,
            )
        )
    db.flush()

    closed_at = values["close_out"]
    report = ClosureReport(
        project_id=project.id,
        sections=dict(values["sections"]),
        section_sources={},
        flags=[],
        created_by=pm.id,
        created_at=at,
    )
    _mark_sections(report, CLOSURE_SECTIONS, values["agent"], pm, at)
    if closed_at is None:
        # Still in closure: the figures are read now, as for any closure report not frozen.
        closure_rules.fill(db, report, project)
    else:
        report.figures_at = report.frozen_at = report.updated_at = closed_at
        report.figures = closure_rules.build_figures(db, project, closed_at.date())
        closure_rules.run_check(report)
    db.add(report)
    db.flush()
    if closed_at is not None and "close_out" in gates.gates:
        _pass_gate(db, gates, "close_out", project, people, closed_at)


def _build_project(
    db: Session,
    project: Project,
    people: dict,
    gates: GatesPolicy,
    rules: ChangesPolicy,
    start: date,
) -> None:
    """A new seeded project's brief, plan and proposal; and, once past its go-ahead gate, its
    baseline 1, change request, delivery and closure history."""
    key = project.seed_key
    if key in BRIEFS:
        db.add(
            ProjectBrief(project_id=project.id, decision_rights=decision_rights(), **BRIEFS[key])
        )
        db.flush()
    plan = _ensure_plan(db, project)
    if key in PLANS:
        _fill_plan(db, plan, PLANS[key], people, start)
    if key in PROPOSALS:
        _seed_proposal(db, project, plan, PROPOSALS[key], people)
    if key == DELIVERY_PROJECT:
        baseline = _seed_go_ahead(db, project, plan, gates, people, _at(start, 9))
        _seed_change(db, project, plan, baseline, rules, people, start)
        _seed_delivery(db, project, plan, start)
    elif key in FINISHED:
        go_ahead = FINISHED[key]["go_ahead"]
        # High-impact AI work had its ethics review at the go-ahead gate first (item 8.4).
        _seed_ethics_round(db, ethics.PROJECT, project, {}, go_ahead - timedelta(days=1))
        _seed_go_ahead(db, project, plan, gates, people, go_ahead)
        _seed_finished(db, project, plan, FINISHED[key], gates, rules, people)


def _build_request(
    db: Session, request: ProjectRequest, values: dict[str, Any], gates: GatesPolicy, people: dict
) -> None:
    """A new seeded request's value case and readiness check, confirmed by its raiser, and the
    sponsor's pass at its approval gate when it is approved."""
    at = values.get("at", SEEDED_AT + timedelta(days=12))
    if "value_case" in values:
        case = dict(values["value_case"])
        benefits = case.pop("benefits")
        db.add(
            ValueCase(
                request_id=request.id,
                **case,
                source="person",
                confirmed_by=request.requested_by,
                confirmed_at=at,
                created_at=at,
                updated_at=at,
                benefits=[
                    ValueCaseBenefit(position=position, **benefit)
                    for position, benefit in enumerate(benefits)
                ],
            )
        )
    if "readiness" in values:
        notes, ratings = values["readiness"], values.get("ratings", {})
        # A yellow area has an action with an owner and a date (R11).
        actions = [
            ReadinessAction(
                area=area,
                position=0,
                description=description,
                owner_id=people[owner].id,
                due_date=due,
            )
            for area, description, owner, due in values.get("actions", ())
        ]
        db.add(
            ReadinessCheck(
                request_id=request.id,
                **{f"{area}_rating": ratings.get(area, "green") for area in notes},
                **{f"{area}_note": note for area, note in notes.items()},
                source="person",
                confirmed_by=request.requested_by,
                confirmed_at=at,
                created_at=at,
                updated_at=at,
                actions=actions,
            )
        )
    if values["status"] in ("submitted", "approved"):
        request.submitted_at = at + timedelta(hours=1)
    db.flush()
    if "ethics" in values:
        _seed_ethics_round(db, ethics.REQUEST, request, values["ethics"], at + timedelta(days=1))
    if values["status"] == "approved":
        reason = values.get("gate_reason")
        _pass_gate(db, gates, "approval", request, people, at + timedelta(days=2), reason=reason)


# --- Past runs and decisions (item 8.6)

# Every seeded history row says so, beside the agent or person it is recorded as.
HISTORY_LABEL = "Demo history written by the seed"
ROUTE, ROTA, INTAKE = DELIVERY_PROJECT, "project-brackenfold-rota", "project-brackenfold-intake"
PLAYBOOK, YARD, STATEMENTS = (
    "project-playbook-refresh",
    "project-quillmere-yard",
    "project-larchwick-statements",
)
REFERRALS, QUEUES, YARD_REQUEST = (
    "request-brackenfold-referrals",
    "request-larchwick-queues",
    "request-quillmere-yard",
)
MODEL_STOPPED = "ValueError: the model stopped early (max_tokens)"
DATABASE_BUSY = "OperationalError: the database was busy; nothing was saved"


@dataclass(frozen=True)
class Past:
    """One row of the seeded history: an agent's run, an orchestrator hold or a person's
    decision. `subject` names what it was about by seed key: a project's, request's or risk's
    own; a proposal's or closure report's project's; and for a status report, lesson or
    deliverable its project's key and its place among the project's (`key:report-1`, by period;
    `key:lesson-2` and `key:deliverable-1`, in the order made). The row names the record by its
    id as it is now (`subject_ids`). `project` is the seed key of the project it belongs to, and
    `by` a demo user's key for a person's row. `saved_risks` are the seed keys of the risks a
    risk agent run saved; the row records their ids in `saved_risk_ids`, as the agent does."""

    agent: str
    subject_type: str
    subject: str
    project: str | None
    at: datetime
    status: str = "ok"
    by: str | None = None
    action: dict[str, Any] = field(default_factory=dict)
    signals: dict[str, Any] | None = None
    output: dict[str, Any] | None = None
    error: str | None = None
    tokens: tuple[int, int] | None = None
    saved_risks: tuple[str, ...] = ()


def _run(agent, subject_type, subject, project, at, status="ok", **fields) -> Past:
    """An agent's run, started by the orchestrator. A failed run saved nothing."""
    return Past(agent, subject_type, subject, project, at, status, **fields)


def _hold(step: str, subject_type: str, subject: str, project, at, by: str, reason: str) -> Past:
    """A person holding an agent's step: the orchestrator's `hold` row, as the hold route writes
    it. The step ran later or is still to run; nothing else changed."""
    return Past(
        "orchestrator",
        subject_type,
        subject,
        project,
        at,
        by=by,
        signals={"step": step, "reason": f"the {step.replace('_', ' ')} step was planned"},
        action={"action": "hold", "reason": reason},
    )


def _decided(agent, subject_type, subject, project, at, by: str, action, **fields) -> Past:
    """A person's decision, as its route records it."""
    return Past(agent, subject_type, subject, project, at, by=by, action=action, **fields)


def history(start: date) -> list[Past]:
    """The seeded history, oldest first. Each agent has runs (a failed one among them) and a
    person's hold on one of its steps, so the Agents page has history (item 8.3); with the rows
    the feature tables hold, the decision log has every kind of decision (item 8.2). A run that
    worked agrees with the records: it drafted text the records label as the agent's, ran in
    shadow and saved nothing, or skipped. Runs near the project in delivery are placed by
    `start`, so each reset's set falls in that project's report periods and in the Agents
    page's windows."""

    def day(offset: int, hour: int) -> datetime:
        return _at(start + timedelta(days=offset), hour)

    # The project in delivery's first two report periods, as its reports have them: the period
    # holding `start`, then the next. Each draft run falls on its own period's last day.
    kind, due_day = PLANS[ROUTE]["report_period"], PLANS[ROUTE]["report_due_day"]
    week_one = report_rules.periods(kind, due_day, start, start)[-1]
    week_two = report_rules.next_period(kind, due_day, week_one)
    shadow = {"mode": "shadow", "saved": False}
    yard_request = next(r for r in REQUESTS if r["seed_key"] == YARD_REQUEST)
    reviewed = yard_request["at"] + timedelta(days=1)
    objection = {"key": "o1", **yard_request["ethics"]["objection"]}
    go_ahead = FINISHED[YARD]["go_ahead"] - timedelta(days=1)
    yard_closure, statements_closure = (
        FINISHED[YARD]["closure_report"],
        FINISHED[STATEMENTS]["closure_report"],
    )
    driver_hours = {"probability": 3, "impact": 4, "score": 12, "band": "Medium", "status": "open"}
    rows = [
        # The requester flagged the yard request high-impact before its ethics review (item 9.6).
        _decided(
            "ethics_review",
            "request",
            YARD_REQUEST,
            YARD,
            reviewed - timedelta(hours=2),
            SECOND_PM,
            {"action": "high_impact_set", "gate": "approval"},
            signals={"high_impact": False},
            output={"high_impact": True},
        ),
        # The approval gate's ethics review round for the yard request, and the go-ahead's.
        _run(
            "ethics_reviewer_agent",
            "request",
            YARD_REQUEST,
            YARD,
            reviewed,
            action={"action": "review", "gate": "approval", "pass": 1, "outcome": OBJECTIONS},
            output={"outcome": OBJECTIONS, "objections": [objection]},
            tokens=(2310, 240),
        ),
        _decided(
            "ethics_review",
            "request",
            YARD_REQUEST,
            YARD,
            reviewed + timedelta(hours=4),
            SECOND_PM,
            {
                "action": "objection_answered",
                "gate": "approval",
                "objection": "o1",
                "answer": CHANGED,
                "reason": yard_request["ethics"]["answer"],
                "simulated_review": True,
            },
        ),
        _run(
            "ethics_reviewer_agent",
            "request",
            YARD_REQUEST,
            YARD,
            reviewed + timedelta(hours=6),
            action={"action": "review", "gate": "approval", "pass": 2, "outcome": NO_OBJECTION},
            output={"outcome": NO_OBJECTION, "objections": []},
            tokens=(2580, 60),
        ),
        _run(
            "ethics_reviewer_agent",
            "project",
            YARD,
            YARD,
            go_ahead,
            action={"action": "review", "gate": "go_ahead", "pass": 1, "outcome": NO_OBJECTION},
            output={"outcome": NO_OBJECTION, "objections": []},
            tokens=(2950, 55),
        ),
        # The closed project's closure report: the agent drafted `delivered` and a lesson, and
        # the project manager confirmed them; the project in closure's likewise.
        _run(
            "closure_agent",
            "closure_report",
            STATEMENTS,
            STATEMENTS,
            statements_closure - timedelta(hours=1),
            "error",
            action={"action": "draft", "mode": "enforce", "saved": False},
            error=MODEL_STOPPED,
            tokens=(3120, 1500),
        ),
        _run(
            "closure_agent",
            "closure_report",
            STATEMENTS,
            STATEMENTS,
            statements_closure,
            action={"action": "draft", "mode": "enforce", "sections": ["delivered"], "lessons": 1},
            tokens=(3140, 610),
        ),
        _decided(
            "closure",
            "closure_report",
            STATEMENTS,
            STATEMENTS,
            statements_closure + timedelta(minutes=30),
            PM,
            {"action": "section_confirmed", "section": "delivered"},
            signals={"source": "agent"},
        ),
        _decided(
            "closure",
            "lesson",
            f"{STATEMENTS}:lesson-2",
            STATEMENTS,
            statements_closure + timedelta(minutes=40),
            PM,
            {"action": "lesson_confirmed"},
            signals={"source": "agent", "status": "suggested"},
            output={"source": "agent", "status": RECORDED},
        ),
        _hold(
            "draft_closure_report",
            "project",
            YARD,
            YARD,
            yard_closure - timedelta(hours=6),
            SECOND_PM,
            "Wait for the last camera hire invoice before the report is drafted.",
        ),
        _run(
            "closure_agent",
            "closure_report",
            YARD,
            YARD,
            yard_closure,
            action={"action": "draft", "mode": "enforce", "sections": ["delivered"], "lessons": 1},
            tokens=(2870, 540),
        ),
        _decided(
            "closure",
            "closure_report",
            YARD,
            YARD,
            yard_closure + timedelta(minutes=30),
            SECOND_PM,
            {"action": "section_confirmed", "section": "delivered"},
            signals={"source": "agent"},
        ),
        # The project in delivery: the risk agent's suggestion the project manager rejected,
        # a risk re-scored into High, escalated and accepted by the sponsor, and the status
        # report agent's drafts of the two published reports.
        _run(
            "risk_agent",
            "project",
            ROUTE,
            ROUTE,
            day(-3, 11),
            action={"action": "suggest", "mode": "enforce"},
            saved_risks=(RISKS[-1]["seed_key"],),
            tokens=(1980, 430),
        ),
        _decided(
            "risk_register",
            "risk",
            RISKS[-1]["seed_key"],
            ROUTE,
            day(-2, 9),
            PM,
            {"action": "reject", "reason": "The route view already keeps the day's route."},
            signals={"status": "proposed", "source": "agent"},
            output={"status": "rejected", "source": "agent"},
        ),
        _hold(
            "draft_status_report",
            "project",
            ROUTE,
            ROUTE,
            _at(week_one.end, 8),
            PM,
            "Wait for the carrier's call at nine before week one is drafted.",
        ),
        _run(
            "status_report_agent",
            "status_report",
            f"{ROUTE}:report-1",
            ROUTE,
            _at(week_one.end, 10),
            action={"action": "draft", "mode": "enforce", "sections": ["summary"]},
            tokens=(2240, 380),
        ),
        _decided(
            "status_report",
            "status_report",
            f"{ROUTE}:report-1",
            ROUTE,
            day(4, 15),
            PM,
            {"action": "section_confirmed", "section": "summary"},
        ),
        _decided(
            "risk_register",
            "risk",
            RISKS[-2]["seed_key"],
            ROUTE,
            day(5, 11),
            PM,
            {"action": "update"},
            signals=driver_hours,
            output={**driver_hours, "probability": 4, "score": 16, "band": "High"},
        ),
        _decided(
            "risk_register",
            "risk",
            RISKS[-2]["seed_key"],
            ROUTE,
            day(5, 11) + timedelta(minutes=1),
            PM,
            {"action": "escalate", "to": Role.SPONSOR.value, "band": "High"},
        ),
        _decided(
            "risk_register",
            "risk",
            RISKS[-2]["seed_key"],
            ROUTE,
            day(6, 10),
            SPONSOR,
            {"action": "accept", "reason": "Planners check hours on every long route."},
            signals={"status": "open", "escalated_to": Role.SPONSOR.value},
            output={
                "status": "accepted",
                "escalated_to": None,
                "review_date": RISKS[-2]["review_date"].isoformat(),
            },
        ),
        _run(
            "status_report_agent",
            "status_report",
            f"{ROUTE}:report-2",
            ROUTE,
            _at(week_two.end, 9),
            "error",
            action={"action": "draft", "mode": "enforce", "saved": False},
            error=MODEL_STOPPED,
            tokens=(2410, 1200),
        ),
        _run(
            "status_report_agent",
            "status_report",
            f"{ROUTE}:report-2",
            ROUTE,
            _at(week_two.end, 10),
            action={"action": "draft", "mode": "enforce", "sections": ["summary", "next"]},
            tokens=(2460, 520),
        ),
        *(
            _decided(
                "status_report",
                "status_report",
                f"{ROUTE}:report-2",
                ROUTE,
                day(11, 15) + timedelta(minutes=minute),
                PM,
                {"action": "section_confirmed", "section": section},
            )
            for minute, section in ((0, "summary"), (5, "next"))
        ),
        # The other agents: a failed run, a person's hold and a run that saved nothing.
        _hold(
            "propose_risks",
            "project",
            ROTA,
            ROTA,
            day(9, 16),
            PM,
            "Wait until Brackenfold confirms the clinics in scope.",
        ),
        _run(
            "risk_agent",
            "project",
            ROTA,
            ROTA,
            day(12, 11),
            "error",
            action={"action": "suggest", "mode": "enforce", "saved_risk_ids": []},
            error=MODEL_STOPPED,
            tokens=(1870, 900),
        ),
        _hold(
            "draft_plan",
            "project",
            PLAYBOOK,
            PLAYBOOK,
            day(12, 9),
            PM,
            "Wait for the practice leads' notes on the current checklists.",
        ),
        _run(
            "planner_agent",
            "project",
            PLAYBOOK,
            PLAYBOOK,
            day(13, 9),
            "error",
            action={"action": "draft_plan", "mode": "enforce", "saved": False},
            error=MODEL_STOPPED,
            tokens=(1520, 2000),
        ),
        _run(
            "planner_agent",
            "project",
            PLAYBOOK,
            PLAYBOOK,
            day(13, 14),
            action={"action": "draft_plan", **shadow},
            tokens=(1540, 1310),
        ),
        _hold(
            "draft_value_case",
            "request",
            REFERRALS,
            None,
            day(13, 16),
            SECOND_PM,
            "Wait: the clinic is sending this year's referral volumes.",
        ),
        _hold(
            "draft_proposal",
            "project",
            INTAKE,
            INTAKE,
            day(13, 17),
            PM,
            "Wait for the nurses' sign-off on the intake rules.",
        ),
        _run(
            "proposal_agent",
            "project",
            INTAKE,
            INTAKE,
            day(14, 9),
            action={"action": "draft", **shadow},
            tokens=(2650, 780),
        ),
        _run(
            "intake_agent",
            "project_request",
            REFERRALS,
            None,
            day(14, 10),
            "error",
            action={"action": "draft", "mode": "enforce", "saved": [], "skipped": []},
            error=MODEL_STOPPED,
            tokens=(1650, 1024),
        ),
        _run(
            "proposal_agent",
            "project",
            INTAKE,
            INTAKE,
            day(15, 9),
            "error",
            action={"action": "draft", "mode": "enforce", "replaced": [], "kept": []},
            error=MODEL_STOPPED,
            tokens=(2700, 1400),
        ),
        _run(
            "intake_agent",
            "project_request",
            REFERRALS,
            None,
            day(15, 10),
            action={"action": "draft", "mode": "shadow", "saved": [], "skipped": []},
            tokens=(1700, 820),
        ),
        _hold(
            "client_answer",
            "proposal",
            ROTA,
            ROTA,
            day(15, 16),
            PM,
            "Hold the simulated answer until the demo shows the proposal.",
        ),
        _run(
            "simulated_client",
            "proposal",
            ROTA,
            ROTA,
            day(16, 9),
            "error",
            action={"action": "client_answer", "applied": False},
            error=DATABASE_BUSY,
        ),
        _run(
            "simulated_client",
            "deliverable",
            f"{ROUTE}:deliverable-1",
            ROUTE,
            day(16, 10),
            "skipped",
            action={
                "action": "client_acceptance",
                "applied": False,
                "reason": "the deliverable isn't offered yet",
            },
        ),
        _hold(
            "ethics_review",
            "request",
            QUEUES,
            None,
            day(16, 10),
            PM,
            "Wait until the two branches' footfall gaps are written up.",
        ),
        _run(
            "ethics_reviewer_agent",
            "request",
            QUEUES,
            None,
            day(16, 15),
            "error",
            action={"action": "review", "gate": "approval", "simulated": True},
            error=MODEL_STOPPED,
            tokens=(2200, 1024),
        ),
    ]
    return sorted(rows, key=lambda row: row.at)


def _cost(agent: str, tokens: tuple[int, int] | None, settings: Any) -> Decimal | None:
    """A run's cost at the agent's prices per million tokens in the settings, worked out as the
    agents' own code does; None for a run with no tokens or an agent with no prices."""
    from app.agents.intake_agent import COST_PLACES, PER_MTOK

    price_in = getattr(settings, f"{agent}_input_usd_per_mtok", None)
    price_out = getattr(settings, f"{agent}_output_usd_per_mtok", None)
    if tokens is None or price_in is None or price_out is None:
        return None
    total = (tokens[0] * price_in + tokens[1] * price_out) / PER_MTOK
    return total.quantize(COST_PLACES, rounding=ROUND_UP)


def subject_ids(db: Session) -> dict[str, dict[str, int]]:
    """Each seeded history subject's record id as it is now, by subject type and `Past.subject`:
    the record each subject's seed key names (see `Past`)."""

    def by_seed_key(model) -> dict[str, int]:
        stmt = select(model.seed_key, model.id).where(model.seed_key.is_not(None))
        return dict(db.execute(stmt).all())

    def by_project(model) -> dict[str, int]:
        stmt = select(Project.seed_key, model.id).join(Project, model.project_id == Project.id)
        return dict(db.execute(stmt.where(Project.seed_key.is_not(None))).all())

    def numbered(stmt, word: str) -> dict[str, int]:
        found: dict[str, int] = {}
        places: dict[str, int] = {}
        for key, id_ in db.execute(stmt.where(Project.seed_key.is_not(None))).all():
            places[key] = places.get(key, 0) + 1
            found[f"{key}:{word}-{places[key]}"] = id_
        return found

    requests = by_seed_key(ProjectRequest)
    return {
        "project": by_seed_key(Project),
        "request": requests,
        "project_request": requests,
        "risk": by_seed_key(Risk),
        "proposal": by_project(ProjectProposal),
        "closure_report": by_project(ClosureReport),
        "status_report": numbered(
            select(Project.seed_key, StatusReport.id)
            .join(Project, StatusReport.project_id == Project.id)
            .order_by(StatusReport.period_start, StatusReport.id),
            "report",
        ),
        "lesson": numbered(
            select(Project.seed_key, Lesson.id)
            .join(Project, Lesson.project_id == Project.id)
            .order_by(Lesson.id),
            "lesson",
        ),
        "deliverable": numbered(
            select(Project.seed_key, PlanDeliverable.id)
            .join(ProjectPlan, PlanDeliverable.plan_id == ProjectPlan.id)
            .join(Project, ProjectPlan.project_id == Project.id)
            .order_by(PlanDeliverable.id),
            "deliverable",
        ),
    }


def seed_history(db: Session, people: dict, start: date, run: str) -> int:
    """Write a fresh set of the seeded history rows, dated from `start` and naming each subject
    by its record's id as it is now (`subject_ids`), as the feature routes do, each tagged with
    the seed run `run` (`app.audit.SEED_RUN`); how many were written. The run gets its
    `pmo_seed_runs` row, which makes it the current one. Older sets are audit and stay as they
    are: nothing is updated or deleted, and the Agents page and the decision log read the latest
    set only (`app.audit.current_history`)."""
    from app.config import get_settings

    settings = get_settings()
    ids = subject_ids(db)
    risk_ids = ids["risk"]
    written = 0
    for past in history(start):
        subject = str(ids[past.subject_type][past.subject])
        person = past.by is not None
        action = dict(past.action)
        if past.saved_risks:
            action["saved_risk_ids"] = sorted(risk_ids[key] for key in past.saved_risks)
        model = None if person else getattr(settings, f"{past.agent}_model", None)
        tokens = past.tokens or (None, None)
        attempt = next_attempt(
            db, agent=past.agent, subject_type=past.subject_type, subject_id=subject, version=1
        )
        db.add(
            AuditDecision(
                agent=past.agent,
                trigger="human" if person else "orchestrator",
                subject_type=past.subject_type,
                subject_id=subject,
                version=1,
                attempt=attempt,
                status=past.status,
                actor_user_id=people[past.by].id if person else None,
                signals={**(past.signals or {}), "label": HISTORY_LABEL},
                output=past.output,
                action_taken={**action, "label": HISTORY_LABEL, SEED_RUN: run},
                model=model if isinstance(model, str) else None,
                input_tokens=tokens[0],
                output_tokens=tokens[1],
                cost_usd=_cost(past.agent, past.tokens, settings),
                error=past.error,
                created_at=past.at,
            )
        )
        db.flush()  # so the next row's attempt sees this one
        written += 1
    if written:
        db.add(SeedRun(run=run))
        db.flush()
    return written


AUDIT_AGENT = "seed"
PORTFOLIO_SUBJECT = "demo_portfolio"
# The keys of a seeded request that describe its history, not its own columns.
REQUEST_HISTORY = ("value_case", "readiness", "ratings", "actions", "at", "gate_reason", "ethics")


IMPORT_SKIPPED = "skipped: the committed export.json and milestones.json are missing"


def _import_pragmattie_sync(db: Session, folder: Path | None) -> str:
    """Import PragMattie Sync's record afresh from its committed files (item 8.5), as
    `python -m app.imports.pragmattie_sync --reset` does; say what happened. Without both files
    it is skipped and says so; a malformed one raises `ImportFailed`, so the seed fails."""
    from app.imports.pragmattie_sync import importer  # the module, for its folder and file names

    folder = folder or importer.HERE
    files = (folder / importer.EXPORT_FILE, folder / importer.SNAPSHOT_FILE)
    if not all(path.is_file() for path in files):
        return IMPORT_SKIPPED
    found = importer.run(db, folder=folder, reset=True)
    return f"imported: project {found.project_id} in stage {found.stage}"


def seed(
    db: Session,
    *,
    reset: bool = False,
    policy: RiskPolicy | None = None,
    import_folder: Path | None = None,
) -> SeedResult:
    """Create or restore the demo portfolio; with `reset`, clear it first and import
    PragMattie Sync's record afresh from the files in `import_folder` (by default the import's
    own folder). Risks are scored from `policy`, by default the risk policy. The policies are
    loaded before anything is written, so a `PolicyError` changes nothing. Adds a fresh set of
    seeded history rows when the run resets or builds a project (`seed_history`), and one audit
    row for the run, whose subject id is the run id the history rows carry. The caller
    commits."""
    policy = policy or risk_policy()
    gates, rules = get_policies().gates, get_changes()
    policies.get_reporting()  # the seeded status reports are rated from it
    start = delivery_start(delivery.today())
    cleared = clear_seeded(db) if reset else Cleared()
    clear_retired(db)
    people = demo_people(db)
    clients = {}
    for values in CLIENTS:
        clients[values["seed_key"]], _ = _upsert(db, Client, values)
    db.flush()
    projects, new_projects = {}, []
    for values in PROJECTS:
        project = dict(values)
        client_key, pm = project.pop("client"), people[project.pop("pm")]
        project["client_id"] = clients[client_key].id if client_key else None
        project.update(pm=pm.display_name, pm_email=pm.email, pm_user_id=pm.id)
        row, new = _upsert(db, Project, project)
        projects[row.seed_key] = row
        if new:
            new_projects.append(row)
    db.flush()
    for values in RISKS:
        risk = dict(values)
        _seed_risk(db, policy, risk, projects[risk.pop("project")].id)
    # Requests first: a finished project's closure report reads its request's value case.
    for values in REQUESTS:
        fields = {k: v for k, v in values.items() if k not in REQUEST_HISTORY}
        fields["client_id"] = clients[fields.pop("client")].id
        fields["requested_by"] = people[fields["requested_by"]].id
        if "project" in fields:
            fields["project_id"] = projects[fields.pop("project")].id
        request, new = _upsert(db, ProjectRequest, fields)
        db.flush()
        if new:
            _build_request(db, request, values, gates, people)
    for project in projects.values():
        if project in new_projects:
            _build_project(db, project, people, gates, rules, start)
        else:
            _ensure_plan(db, project)
    # A reset, or a run that built a project, writes the history afresh for the records as they
    # now are; a plain run over an unchanged portfolio keeps the current set.
    run = uuid.uuid4().hex
    fresh = reset or bool(new_projects) or current_seed_run(db) is None
    written = seed_history(db, people, start, run) if fresh else 0
    result = SeedResult(len(CLIENTS), len(PROJECTS), len(REQUESTS), len(RISKS), cleared)
    if reset:
        result.imported = _import_pragmattie_sync(db, import_folder)
    reports = ROUTING["reports"]
    finished = FINISHED.values()
    record_decision(
        db,
        agent=AUDIT_AGENT,
        trigger="human",
        subject_type=PORTFOLIO_SUBJECT,
        subject_id=run,
        status="ok",
        signals={"actor": "system", "command": f"python -m app.seed{' --reset' if reset else ''}"},
        action_taken={
            "action": "reset_portfolio" if reset else "seed_portfolio",
            "seeded": {
                "clients": result.clients,
                "projects": result.projects,
                "requests": result.requests,
                "risks": result.risks,
                # One more status report: the current period's empty draft.
                "status_reports": len(reports) + 1,
                "closure_reports": len(FINISHED),
                "lessons": sum(len(f["lessons"]) for f in finished),
            },
            # Text seeded as the agents', labelled so on each row.
            "agent_labelled": {
                "status_report_sections": sum(len(r["agent"]) for r in reports),
                "closure_report_sections": sum(len(f["agent"]) for f in finished),
                "lessons": sum(1 for f in finished for x in f["lessons"] if x["source"] == "agent"),
            },
            # Past runs and decisions, labelled as seeded history (item 8.6): a fresh set tagged
            # with this run's id when it writes one; older sets are kept, never rewritten.
            "history_rows": {"written": written, "total": len(history(start))},
            "pragmattie_sync_import": result.imported,
            "cleared": asdict(cleared) if reset else None,
        },
    )
    return result


# --- `seed users`

AUDIT_SUBJECT = "demo_users"
PASSWORD_BYTES = 18  # token_urlsafe(18) gives 24 characters, about 144 bits.


@dataclass(frozen=True, repr=False)
class DemoLogin:
    role: str
    email: str
    password: str
    active: bool = True

    def __repr__(self) -> str:
        # Never show the password, even by accident in a traceback or a debugger.
        return f"DemoLogin(role={self.role!r}, email={self.email!r})"


def seed_users(db: Session) -> list[DemoLogin]:
    """Create or restore the demo users with new random passwords, and add one audit row. Each
    is active unless its role is in `INACTIVE_ROLES`, as `seed` leaves it.

    The passwords are returned and nowhere else. The caller commits, then hands them over."""
    logins = []
    for values in demo_users():
        user = db.scalar(select(User).where(User.email == values["email"]))
        if user is None:
            user = User(email=values["email"])
            db.add(user)
        password = secrets.token_urlsafe(PASSWORD_BYTES)
        user.display_name = values["display_name"]
        user.role = values["role"]
        user.is_active = seeded_active(values["role"])
        user.password_hash = hash_password(password)
        user.failed_logins = 0
        user.failed_window_started_at = None
        user.locked_until = None
        logins.append(DemoLogin(values["role"], values["email"], password, user.is_active))
    db.flush()
    record_decision(
        db,
        agent=AUDIT_AGENT,
        trigger="human",
        subject_type=AUDIT_SUBJECT,
        subject_id=uuid.uuid4().hex,
        status="ok",
        signals={"actor": "system", "command": "python -m app.seed users"},
        action_taken={
            "action": "seed_demo_users",
            "roles": [login.role for login in logins],
            "users": len(logins),
        },
    )
    return logins


class PasswordFileRefused(Exception):
    """The password file is not a safe place for the passwords. The message says why."""


def _git(path: Path, *args: str) -> int:
    """Run git in `path`'s folder and return its exit code. Raises PasswordFileRefused when git
    is missing or can't run, so the caller fails closed."""
    git = shutil.which("git")
    if git is None:
        raise PasswordFileRefused(
            "git is not installed here, so the git-ignore rule can't be checked"
        )
    try:
        result = subprocess.run(
            [git, *args, "--", str(path)],
            cwd=path.parent,
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PasswordFileRefused(f"git could not run ({type(exc).__name__})") from None
    return result.returncode


def check_password_file(path: Path) -> Path:
    """The absolute path, if git confirms it is ignored and untracked. Otherwise refuse."""
    path = Path(os.path.abspath(path))
    if not path.parent.is_dir():
        raise PasswordFileRefused(f"the folder {path.parent} does not exist")
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise PasswordFileRefused(f"{path} is not a plain file")
    if _git(path, "ls-files", "--error-unmatch") == 0:
        raise PasswordFileRefused(f"{path} is tracked by git; it must never be overwritten")
    ignored = _git(path, "check-ignore", "-q")
    if ignored == 1:
        raise PasswordFileRefused(f"{path} is not git-ignored (try a name like demo-passwords.txt)")
    if ignored != 0:
        raise PasswordFileRefused(
            f"git can't say whether {path} is ignored (is it in a repository?)"
        )
    return path


def open_password_file(path: Path) -> tuple[int, bool]:
    """Open (creating if needed) the file with owner-only access, without truncating it, so a run
    that fails later leaves an earlier file intact. Returns the descriptor and whether it is new.
    Windows ignores the mode; there the git-ignore rule and the user's profile protect it."""
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags | os.O_EXCL, 0o600)
        created = True
    except FileExistsError:
        fd = os.open(path, flags, 0o600)
        created = False
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)  # tighten a file that already existed, before anything is written
    return fd, created


def format_logins(logins: list[DemoLogin]) -> str:
    rows = [("role", "email", "password"), *((x.role, x.email, x.password) for x in logins)]
    widths = [max(len(row[i]) for row in rows) for i in range(2)]
    lines = [f"{r[0]:<{widths[0]}}  {r[1]:<{widths[1]}}  {r[2]}" for r in rows]
    lines += [
        f"Note: {x.email} ({x.role}) is inactive: {INACTIVE_ROLES[x.role]}."
        for x in logins
        if not x.active
    ]
    return "\n".join(lines) + "\n"


def _run_users(args: argparse.Namespace) -> int:
    # Every refusal comes before the database is touched, so a refused run rotates nothing.
    fd, created, path = None, False, None
    if args.password_file is not None:
        try:
            path = check_password_file(args.password_file)
            fd, created = open_password_file(path)
        except PasswordFileRefused as exc:
            print(f"Refused: {exc}. Nothing was changed.", file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"Refused: can't open the password file ({exc.strerror}).", file=sys.stderr)
            return 2
    elif os.environ.get("CI"):
        print(
            "Refused: CI is set and CI logs may be public, so passwords are never printed there. "
            "Use --password-file with a git-ignored path. Nothing was changed.",
            file=sys.stderr,
        )
        return 2

    return write_demo_users(
        fd,
        created,
        path,
        failure="Seed failed: {error}. Has `alembic upgrade head` run?",
        shown="Seeded {count} demo users. Shown once only; re-run to rotate.",
        saved="Seeded {count} demo users; their passwords are in {path}.",
    )


def write_demo_users(
    fd: int | None, created: bool, path: Path | None, *, failure: str, shown: str, saved: str
) -> int:
    """Seed the demo users and write their logins to an already checked and opened password
    file `fd`, or print them once when `fd` is None. On a database error the file is closed, and
    removed if this run created it. Always closes `fd`. The messages are format strings:
    `failure` gets `{error}` (the error's type only), `shown` `{count}`, `saved` `{count}` and
    `{path}`."""
    from app.db import SessionLocal

    try:
        try:
            with SessionLocal() as db:
                logins = seed_users(db)
                db.commit()
        except SQLAlchemyError as exc:
            print(failure.format(error=type(exc).__name__), file=sys.stderr)
            if fd is not None:
                os.close(fd)
                fd = None
                if created:
                    path.unlink(missing_ok=True)
            return 1

        text = format_logins(logins)
        if fd is None:
            print(text, end="")
            print(shown.format(count=len(logins)))
            return 0
        os.ftruncate(fd, 0)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = None  # the handle closes it now
            handle.write(text)
        print(saved.format(count=len(logins), path=path))
        return 0
    finally:
        if fd is not None:
            os.close(fd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.seed", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--reset",
        action="store_true",
        help="restore the demo portfolio exactly, clearing the orchestrator's work too",
    )
    commands = parser.add_subparsers(dest="command")
    users = commands.add_parser(
        "users", help="create or restore the demo users, with new random passwords"
    )
    users.add_argument(
        "--password-file",
        type=Path,
        metavar="PATH",
        help="write the passwords to this git-ignored file (mode 0600) instead of the terminal",
    )
    args = parser.parse_args(argv)
    if args.command == "users":
        if args.reset:
            parser.error("--reset applies to the demo portfolio, not to users")
        return _run_users(args)

    # Imported here: app.db builds its engine from the settings on import.
    from app.db import SessionLocal

    try:
        with SessionLocal() as db:
            result = seed(db, reset=args.reset)
            db.commit()
    except SQLAlchemyError as exc:
        name = type(exc).__name__
        print(f"Seed failed: {name}. Has `alembic upgrade head` run?", file=sys.stderr)
        return 1
    except PolicyError as exc:
        print(f"Seed failed: a policy could not be loaded: {exc}", file=sys.stderr)
        return 1
    except ImportFailed as exc:
        print(f"Seed failed: the PragMattie Sync import stopped: {exc}", file=sys.stderr)
        return 1
    if args.reset:
        c = result.cleared
        print(
            f"Cleared {c.clients} clients, {c.projects} projects, {c.requests} requests, "
            f"{c.orchestrator_actions} orchestrator actions and {c.inbox_items} inbox items."
        )
        print(f"PragMattie Sync import {result.imported}.")
    print(
        f"Seeded {result.clients} clients, {result.projects} projects, {result.requests} requests "
        f"and {result.risks} risks."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
