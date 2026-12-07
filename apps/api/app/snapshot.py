"""What the gate checks, the orchestrator's next steps and the board read, in batches (item 9.7).

A `Snapshot` reads each kind of record (plans, risks, proposals, baselines, audit rows and so on)
with one query for every subject in its scope the first time any of them is asked for, and then
answers from memory. Its scope is the requests and projects it is given, and everything that
belongs to them (their plans, deliverables, proposals, reports, risks). The board and
`orchestrator.next_steps` give it every subject they show, so they run the same number of
statements however large the portfolio is.

A record outside the scope is read on its own when asked for, so a snapshot of nothing
(`of(db)`) reads exactly the records one check needs, as before. The checks and the next steps
have one implementation, which reads a snapshot: a caller with a session gets a one-subject one,
so the board, the inbox, the gates and the orchestrator always get the same answers.

A snapshot is read-only and short-lived: it lives for one read of the board, one set of next
steps or one check, and never across a write.
"""

from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.audit import not_seeded_history
from app.models import (
    AuditDecision,
    ChangeRequest,
    Client,
    ClosureBenefit,
    ClosureReport,
    DeliverableAcceptance,
    EthicsReview,
    Lesson,
    PlanDeliverable,
    PlanEstimateLine,
    PlanMilestone,
    Project,
    ProjectBaseline,
    ProjectBrief,
    ProjectPlan,
    ProjectProposal,
    ProjectRequest,
    ProposalEvent,
    ReadinessCheck,
    Risk,
    StatusReport,
    StatusReportRead,
    User,
    ValueCase,
    ValueCaseBenefit,
)
from app.models.closure import RECORDED
from app.roles import Role


def _group(rows: Iterable[Any], key: Callable[[Any], int]) -> dict[int, list[Any]]:
    found: dict[int, list[Any]] = {}
    for row in rows:
        found.setdefault(key(row), []).append(row)
    return found


class Snapshot:
    """The records of a set of requests and projects, read one query per kind on first use."""

    def __init__(
        self,
        db: Session,
        requests: Iterable[ProjectRequest] = (),
        projects: Iterable[Project] = (),
    ) -> None:
        self.db = db
        self.request_ids: set[int] = set()
        self.project_ids: set[int] = set()
        self.client_ids: set[int] = set()
        self._found: dict[Any, dict[Any, Any]] = {}
        self._once: dict[str, Any] = {}
        self.add(requests, projects)

    def add(
        self, requests: Iterable[ProjectRequest] = (), projects: Iterable[Project] = ()
    ) -> None:
        """Widen the scope. A kind already read reads the new subjects on its next use."""
        requests, projects = list(requests), list(projects)
        self.request_ids.update(r.id for r in requests)
        self.project_ids.update(p.id for p in projects)
        self.client_ids.update(s.client_id for s in [*requests, *projects] if s.client_id)

    # --- The reading engine

    def _lookup(
        self,
        kind: Any,
        key: Any,
        scope: Callable[[], Iterable[Any]],
        load: Callable[[list[Any]], dict[Any, Any]],
        empty: Callable[[], Any] = lambda: None,
    ) -> Any:
        """`key`'s record of `kind`. On a miss, read it together with every key in `scope` not
        read yet, in one query."""
        return self._lookup_many(kind, [key], scope, load, empty)[key]

    def _lookup_many(
        self,
        kind: Any,
        keys: Iterable[Any],
        scope: Callable[[], Iterable[Any]],
        load: Callable[[list[Any]], dict[Any, Any]],
        empty: Callable[[], Any] = lambda: None,
    ) -> dict[Any, Any]:
        """Each of `keys`' records of `kind`. If any is missing, read the missing ones together
        with every key in `scope` not read yet, in one query."""
        found = self._found.setdefault(kind, {})
        wanted = set(keys)
        missing = {k for k in wanted if k not in found}
        if missing:
            missing |= {k for k in scope() if k not in found}
            rows = load(sorted(missing))
            for k in missing:
                found[k] = rows[k] if k in rows else empty()
        return {k: found[k] for k in wanted}

    def _one(self, name: str, load: Callable[[], Any]) -> Any:
        if name not in self._once:
            self._once[name] = load()
        return self._once[name]

    # --- Scopes: the keys of everything that belongs to the subjects

    def _projects(self) -> set[int]:
        return self.project_ids

    def _requests(self) -> set[int]:
        found = set(self.request_ids)
        for project_id in self.project_ids:
            request = self.request_of_project(project_id)
            if request is not None:
                found.add(request.id)
        return found

    def _plans(self) -> list[int]:
        return [p.id for i in self.project_ids if (p := self.plan(i)) is not None]

    def _deliverables(self) -> list[int]:
        return [d.id for plan_id in self._plans() for d in self.deliverables(plan_id)]

    def _proposals(self) -> list[int]:
        return [p.id for i in self.project_ids for p in self.proposals(i)]

    def _reports(self) -> list[int]:
        return [r.id for i in self.project_ids for r in self.reports(i)]

    def _risks(self) -> list[int]:
        return [r.id for i in self.project_ids for r in self.risks(i)]

    def _closure_reports(self) -> list[int]:
        return [r.id for i in self.project_ids if (r := self.closure_report(i)) is not None]

    def _owners(self) -> set[int]:
        """The users who own a milestone of a plan, or a readiness action, in the scope."""
        found = {
            m.owner_user_id
            for plan_id in self._plans()
            for m in self.milestones(plan_id)
            if m.owner_user_id is not None
        }
        for request_id in self._requests():
            check = self.readiness(request_id)
            if check is not None:
                found.update(a.owner_id for a in check.actions if a.owner_id is not None)
        return found

    def _clients(self) -> set[int]:
        return self.client_ids

    # --- By project

    def _by_project(self, model: type, key: Any, *, order: Any = None, many: bool = True) -> Any:
        def load(ids: list[int]) -> dict[int, Any]:
            stmt = select(model).where(model.project_id.in_(ids))
            if order is not None:
                stmt = stmt.order_by(*order)
            rows = self.db.scalars(stmt)
            if many:
                return _group(rows, lambda r: r.project_id)
            return {r.project_id: r for r in rows}

        return self._lookup(
            (model.__name__, many), key, self._projects, load, list if many else lambda: None
        )

    def plan(self, project_id: int) -> ProjectPlan | None:
        return self._by_project(ProjectPlan, project_id, many=False)

    def brief(self, project_id: int) -> ProjectBrief | None:
        return self._by_project(ProjectBrief, project_id, many=False)

    def closure_report(self, project_id: int) -> ClosureReport | None:
        return self._by_project(ClosureReport, project_id, many=False)

    def request_of_project(self, project_id: int) -> ProjectRequest | None:
        return self._by_project(ProjectRequest, project_id, many=False)

    def proposals(self, project_id: int) -> list[ProjectProposal]:
        """Oldest first."""
        return self._by_project(ProjectProposal, project_id, order=(ProjectProposal.id,))

    def risks(self, project_id: int) -> list[Risk]:
        """Every risk, whatever its status, oldest first."""
        return self._by_project(Risk, project_id, order=(Risk.id,))

    def changes(self, project_id: int) -> list[ChangeRequest]:
        """Every change request, oldest first."""
        return self._by_project(ChangeRequest, project_id, order=(ChangeRequest.id,))

    def reports(self, project_id: int) -> list[StatusReport]:
        """Every status report, oldest first."""
        return self._by_project(StatusReport, project_id, order=(StatusReport.id,))

    def baselines(self, project_id: int) -> list[ProjectBaseline]:
        """By number, first first."""
        return self._by_project(ProjectBaseline, project_id, order=(ProjectBaseline.number,))

    def first_baseline(self, project_id: int) -> ProjectBaseline | None:
        return next((b for b in self.baselines(project_id) if b.number == 1), None)

    def latest_baseline(self, project_id: int) -> ProjectBaseline | None:
        found = self.baselines(project_id)
        return found[-1] if found else None

    def closure_benefits(self, project_id: int) -> dict[int, ClosureBenefit]:
        """Each benefit as measured at close, by the value case benefit's id."""
        rows = self._by_project(ClosureBenefit, project_id)
        return {b.benefit_id: b for b in rows}

    def recorded_lessons(self, project_id: int) -> list[Lesson]:
        lessons = self._by_project(Lesson, project_id, order=(Lesson.id,))
        return [lesson for lesson in lessons if lesson.status == RECORDED]

    def value_case_benefits(self, project_id: int) -> list[ValueCaseBenefit]:
        """The benefits of the value case of the request the project came from, in order."""
        request = self.request_of_project(project_id)
        case = self.value_case(request.id) if request is not None else None
        if case is None:
            return []
        return sorted(case.benefits, key=lambda b: (b.position, b.id))

    # --- By request

    def _by_request(self, model: type, request_id: int, related: Any) -> Any:
        def load(ids: list[int]) -> dict[int, Any]:
            stmt = select(model).where(model.request_id.in_(ids)).options(selectinload(related))
            return {r.request_id: r for r in self.db.scalars(stmt)}

        return self._lookup(model.__name__, request_id, self._requests, load)

    def value_case(self, request_id: int) -> ValueCase | None:
        return self._by_request(ValueCase, request_id, ValueCase.benefits)

    def readiness(self, request_id: int) -> ReadinessCheck | None:
        return self._by_request(ReadinessCheck, request_id, ReadinessCheck.actions)

    # --- By plan

    def _by_plan(self, model: type, plan_id: int, order: tuple) -> list[Any]:
        def load(ids: list[int]) -> dict[int, Any]:
            stmt = select(model).where(model.plan_id.in_(ids)).order_by(*order)
            return _group(self.db.scalars(stmt), lambda r: r.plan_id)

        return self._lookup(model.__name__, plan_id, self._plans, load, list)

    def deliverables(self, plan_id: int) -> list[PlanDeliverable]:
        """Oldest first."""
        return self._by_plan(PlanDeliverable, plan_id, (PlanDeliverable.id,))

    def milestones(self, plan_id: int) -> list[PlanMilestone]:
        """In date order (id breaks ties), as `app.plans.milestones_of`."""
        return self._by_plan(PlanMilestone, plan_id, (PlanMilestone.target_date, PlanMilestone.id))

    def estimate_lines(self, plan_id: int) -> list[PlanEstimateLine]:
        """Oldest first."""
        return self._by_plan(PlanEstimateLine, plan_id, (PlanEstimateLine.id,))

    # --- By deliverable, proposal and report

    def latest_acceptance(self, deliverable_id: int) -> DeliverableAcceptance | None:
        """The deliverable's newest offer or answer."""

        def load(ids: list[int]) -> dict[int, Any]:
            stmt = (
                select(DeliverableAcceptance)
                .where(DeliverableAcceptance.deliverable_id.in_(ids))
                .order_by(DeliverableAcceptance.id)
            )
            return {row.deliverable_id: row for row in self.db.scalars(stmt)}

        return self._lookup("acceptance", deliverable_id, self._deliverables, load)

    def sent_at(self, proposal_id: int) -> datetime | None:
        """When the proposal was marked sent: its newest `sent` event."""

        def load(ids: list[int]) -> dict[int, Any]:
            stmt = (
                select(ProposalEvent.proposal_id, ProposalEvent.created_at)
                .where(ProposalEvent.proposal_id.in_(ids), ProposalEvent.kind == "sent")
                .order_by(ProposalEvent.id)
            )
            return {row.proposal_id: row.created_at for row in self.db.execute(stmt)}

        return self._lookup("sent_at", proposal_id, self._proposals, load)

    def readers(self, report_id: int) -> set[int]:
        """The users who opened the status report."""

        def load(ids: list[int]) -> dict[int, Any]:
            stmt = select(StatusReportRead.report_id, StatusReportRead.user_id).where(
                StatusReportRead.report_id.in_(ids)
            )
            found: dict[int, set[int]] = {}
            for row in self.db.execute(stmt):
                found.setdefault(row.report_id, set()).add(row.user_id)
            return found

        return self._lookup("readers", report_id, self._reports, load, set)

    def ethics_rows(self, gate_id: str, subject_type: str, subject_id: int) -> list[EthicsReview]:
        """Every review, answer and overrule at the subject's gate, oldest first."""

        def load(ids: list[int]) -> dict[int, Any]:
            stmt = (
                select(EthicsReview)
                .where(
                    EthicsReview.gate_id == gate_id,
                    EthicsReview.subject_type == subject_type,
                    EthicsReview.subject_id.in_(ids),
                )
                .order_by(EthicsReview.id)
            )
            return _group(self.db.scalars(stmt), lambda r: r.subject_id)

        scope = self._projects if subject_type == "project" else (lambda: self.request_ids)
        return self._lookup(("ethics", gate_id, subject_type), subject_id, scope, load, list)

    # --- Audit rows

    def agent_ran(self, agent: str, subject_type: str, subject_id: int) -> bool:
        """Whether `agent` has a successful run recorded for the subject, a project (the demo
        data's seeded history doesn't count: `app.audit.not_seeded_history`)."""

        def load(ids: list[int]) -> dict[int, Any]:
            stmt = select(AuditDecision.subject_id).where(
                AuditDecision.agent == agent,
                AuditDecision.subject_type == subject_type,
                AuditDecision.subject_id.in_([str(i) for i in ids]),
                AuditDecision.status == "ok",
                not_seeded_history(),
            )
            return {int(found): True for found in self.db.scalars(stmt.distinct())}

        kind = ("ran", agent, subject_type)
        return self._lookup(kind, subject_id, self._projects, load, lambda: False)

    def enforce_ran(
        self, agent: str, subject_type: str, subject_id: int, *, closure: bool = False
    ) -> bool:
        """Whether `agent` has saved a draft (an `enforce` run) on the subject, a status report
        or (`closure`) a closure report; the seeded history doesn't count."""

        def load(ids: list[int]) -> dict[int, Any]:
            stmt = select(AuditDecision.subject_id, AuditDecision.action_taken).where(
                AuditDecision.agent == agent,
                AuditDecision.subject_type == subject_type,
                AuditDecision.subject_id.in_([str(i) for i in ids]),
                AuditDecision.status == "ok",
                not_seeded_history(),
            )
            found: dict[int, bool] = {}
            for row in self.db.execute(stmt):
                action = row.action_taken
                if isinstance(action, dict) and action.get("mode") == "enforce":
                    found[int(row.subject_id)] = True
            return found

        scope = self._closure_reports if closure else self._reports
        kind = ("enforce", agent, subject_type)
        return self._lookup(kind, subject_id, scope, load, lambda: False)

    def newest_action(self, agent: str, subject_type: str, subject_id: int) -> Any:
        """The `action_taken` of `agent`'s newest successful run on the subject, a risk (seeded
        history included), or None."""

        def load(ids: list[int]) -> dict[int, Any]:
            stmt = (
                select(AuditDecision.subject_id, AuditDecision.action_taken)
                .where(
                    AuditDecision.agent == agent,
                    AuditDecision.subject_type == subject_type,
                    AuditDecision.subject_id.in_([str(i) for i in ids]),
                    AuditDecision.status == "ok",
                )
                .order_by(AuditDecision.id)
            )
            return {int(row.subject_id): row.action_taken for row in self.db.execute(stmt)}

        return self._lookup(("newest", agent, subject_type), subject_id, self._risks, load)

    # --- Users and clients

    def active_user_ids(self, user_ids: Iterable[int | None]) -> set[int]:
        """Those of `user_ids` that belong to an active user. Reads only the users asked about
        and the owners in the scope (`_owners`), never the whole table."""

        def load(ids: list[int]) -> dict[int, Any]:
            stmt = select(User.id).where(User.id.in_(ids), User.is_active.is_(True))
            return {found: True for found in self.db.scalars(stmt)}

        wanted = [i for i in user_ids if i is not None]
        if not wanted:
            return set()
        found = self._lookup_many("active", wanted, self._owners, load, lambda: False)
        return {i for i, active in found.items() if active}

    def reviewers_on_staff(self) -> bool:
        """Whether an active user holds the ethics reviewer role."""
        stmt = select(func.count(User.id)).where(
            User.role == Role.ETHICS_REVIEWER, User.is_active.is_(True)
        )
        return self._one("reviewers", lambda: (self.db.scalar(stmt) or 0) > 0)

    def client(self, client_id: int | None) -> Client | None:
        """The client, read with every client the scope's subjects belong to."""
        if client_id is None:
            return None

        def load(ids: list[int]) -> dict[int, Any]:
            return {c.id: c for c in self.db.scalars(select(Client).where(Client.id.in_(ids)))}

        return self._lookup("client", client_id, self._clients, load)

    def project(self, project_id: int) -> Project | None:
        return self.db.get(Project, project_id)


Source = Session | Snapshot


def of(source: Source) -> Snapshot:
    """`source` when it is a snapshot; else a snapshot of nothing, which reads each record on
    its own when asked for."""
    return source if isinstance(source, Snapshot) else Snapshot(source)
