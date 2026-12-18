import inspect
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.audit as audit_module
from app.audit import count_decisions, list_decisions, record_decision
from app.db import SessionLocal, engine
from app.models import AuditDecision, Base, User
from app.models.audit import AppendOnlyError


@pytest.fixture
def db():
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            yield session
    finally:
        Base.metadata.drop_all(engine)


def _fields(**overrides):
    fields = {
        "agent": "triage",
        "trigger": "agent",
        "subject_type": "issue",
        "subject_id": "3",
        "version": 1,
        "attempt": 1,
        "status": "ok",
        "tier": "T2",
    }
    return fields | overrides


def test_record_decision_flushes_and_joins_the_callers_transaction(db):
    row = record_decision(db, **_fields(signals={"size": "small"}))
    # Flushed: it has an id and the same session can read it back.
    assert row.id is not None
    assert db.scalar(select(AuditDecision.signals).where(AuditDecision.id == row.id)) == {
        "size": "small"
    }
    # Not committed: another connection cannot see it, and a rollback removes it.
    with Session(engine) as other:
        assert other.scalar(select(AuditDecision).where(AuditDecision.id == row.id)) is None
    db.rollback()
    assert count_decisions(db) == 0


def test_record_decision_rejects_unknown_fields(db):
    with pytest.raises(TypeError, match="colour"):
        record_decision(db, **_fields(colour="red"))
    for managed in ("id", "created_at"):
        with pytest.raises(TypeError, match=managed):
            record_decision(db, **_fields(**{managed: None}))


def test_duplicate_attempt_is_rejected(db):
    record_decision(db, **_fields())
    db.commit()
    with pytest.raises(IntegrityError):
        record_decision(db, **_fields(status="error"))
    db.rollback()
    # A new attempt for the same subject and version is fine.
    record_decision(db, **_fields(attempt=2))
    assert count_decisions(db) == 2


@pytest.mark.parametrize(("field", "value"), [("trigger", "robot"), ("status", "maybe")])
def test_closed_value_sets_are_enforced(db, field, value):
    with pytest.raises(IntegrityError):
        record_decision(db, **_fields(**{field: value}))


def test_correction_is_a_new_row_that_supersedes_the_original(db):
    original = record_decision(db, **_fields(output={"tier": "T1"}))
    db.commit()
    correction = record_decision(
        db,
        **_fields(
            trigger="human",
            attempt=2,
            human_override={"tier": "T2"},
            supersedes_id=original.id,
            actor_user_id=7,
        ),
    )
    db.commit()
    db.expire_all()
    first = db.get(AuditDecision, original.id)
    assert first.output == {"tier": "T1"} and first.human_override is None
    assert correction.supersedes_id == original.id
    assert count_decisions(db) == 2


def test_no_update_or_delete_is_exposed():
    names = [name for name, _ in inspect.getmembers(audit_module, inspect.isfunction)]
    for name in names:
        assert not any(word in name for word in ("update", "delete", "remove", "edit")), name
    source = inspect.getsource(audit_module)
    for call in ("update(", "delete(", ".merge("):
        assert call not in source


def test_cost_is_stored_to_six_places_and_tokens_round_trip(db):
    row = record_decision(
        db,
        **_fields(model="claude-opus-5-5", input_tokens=10, output_tokens=20, cost_usd="0.012345"),
    )
    db.commit()
    db.expire_all()
    stored = db.get(AuditDecision, row.id)
    assert stored.cost_usd == Decimal("0.012345")
    assert AuditDecision.__table__.c.cost_usd.type.scale == 6
    assert (stored.input_tokens, stored.output_tokens) == (10, 20)


def _seed(db):
    same_time = datetime(2026, 10, 31, 12, 0, 0)
    specs = [
        {"agent": "triage", "subject_id": "1", "status": "ok", "tier": "T1"},
        {"agent": "triage", "subject_id": "2", "status": "error", "tier": "T2"},
        {"agent": "builder", "subject_id": "1", "status": "ok", "tier": "T2"},
        {"agent": "builder", "subject_id": "2", "status": "rejected", "tier": "T3"},
        {"agent": "reviewer", "subject_id": "1", "status": "skipped", "tier": "T2"},
    ]
    # Rows are built directly so they can share one timestamp; record_decision always sets it.
    rows = [AuditDecision(**_fields(created_at=same_time, **spec)) for spec in specs]
    db.add_all(rows)
    db.commit()
    return rows


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({}, 5),
        ({"agent": "triage"}, 2),
        ({"subject_type": "issue", "subject_id": "1"}, 3),
        ({"status": "ok"}, 2),
        ({"tier": "T2"}, 3),
        ({"agent": "builder", "tier": "T2"}, 1),
        ({"agent": "nobody"}, 0),
    ],
)
def test_list_and_count_share_filters(db, filters, expected):
    _seed(db)
    assert count_decisions(db, **filters) == expected
    rows = list_decisions(db, limit=100, **filters)
    assert len(rows) == expected
    for key, value in filters.items():
        assert all(getattr(row, key) == value for row in rows)


def test_list_is_newest_first_and_stable_when_timestamps_tie(db):
    rows = _seed(db)
    later = AuditDecision(**_fields(agent="late", created_at=datetime(2026, 11, 1)))
    db.add(later)
    db.commit()
    seen = []
    for offset in (0, 2, 4):
        seen += [row.id for row in list_decisions(db, limit=2, offset=offset)]
    # Newest first, then id descending among the tied timestamps; pages never overlap.
    assert seen == [later.id] + sorted((row.id for row in rows), reverse=True)


def test_api_returns_a_page_with_money_as_a_string(db, client, sign_in):
    sign_in(client, db, "auditor")
    _seed(db)
    record_decision(db, **_fields(agent="costed", cost_usd=Decimal("1.5"), output={"ok": True}))
    db.commit()

    body = client.get("/api/v1/audit", params={"agent": "costed"}).json()
    assert body["total"] == 1 and body["limit"] == 50 and body["offset"] == 0
    item = body["items"][0]
    assert item["cost_usd"] == "1.50"
    assert item["trigger"] == "agent" and item["output"] == {"ok": True}

    page = client.get("/api/v1/audit", params={"limit": 2, "offset": 1, "tier": "T2"}).json()
    assert page["total"] == 4 and len(page["items"]) == 2
    assert page["items"][0]["cost_usd"] is None


@pytest.mark.parametrize(
    ("stored", "shown"),
    [("0.004999", "0.00"), ("0.005000", "0.01"), ("1.234999", "1.23"), ("12.345678", "12.35")],
)
def test_api_shows_a_six_place_cost_as_two_decimals(db, client, sign_in, stored, shown):
    sign_in(client, db, "auditor")
    record_decision(db, **_fields(cost_usd=Decimal(stored)))
    db.commit()
    item = client.get("/api/v1/audit").json()["items"][0]
    assert item["cost_usd"] == shown


def test_api_validates_paging(db, client, sign_in):
    sign_in(client, db, "auditor")
    assert client.get("/api/v1/audit", params={"limit": 101}).status_code == 422
    assert client.get("/api/v1/audit", params={"offset": -1}).status_code == 422


def test_api_filters_by_person_and_names_them(db, client, sign_in):
    auditor = sign_in(client, db, "auditor")
    other = User(
        email="pm@pmo.example",
        display_name="Pat Example",
        password_hash="not-a-real-hash",
        role="project_manager",
    )
    db.add(other)
    db.commit()
    record_decision(db, **_fields(agent="robot"))
    record_decision(db, **_fields(agent="person", trigger="human", actor_user_id=other.id))
    record_decision(db, **_fields(agent="self", trigger="human", actor_user_id=auditor.id))
    db.commit()

    items = client.get("/api/v1/audit").json()["items"]
    names = {item["agent"]: item["actor_name"] for item in items}
    # A person's display name, and null for an agent.
    assert names == {"robot": None, "person": "Pat Example", "self": auditor.display_name}
    # And their role (item 11.5), null for an agent.
    roles = {item["agent"]: item["actor_role"] for item in items}
    assert roles == {"robot": None, "person": "project_manager", "self": "auditor"}

    body = client.get("/api/v1/audit", params={"actor_user_id": other.id}).json()
    assert body["total"] == 1
    assert body["items"][0]["agent"] == "person"
    assert body["items"][0]["actor_user_id"] == other.id
    assert body["items"][0]["actor_name"] == "Pat Example"
    assert client.get("/api/v1/audit", params={"actor_user_id": 999}).json()["total"] == 0
    assert client.get("/api/v1/audit", params={"actor_user_id": "x"}).status_code == 422


@pytest.mark.parametrize("role", ["sponsor", "project_manager"])
def test_api_refuses_roles_without_audit_read(db, client, sign_in, role):
    sign_in(client, db, role)
    assert client.get("/api/v1/audit").status_code == 403
    assert client.get("/api/v1/audit", params={"actor_user_id": 1}).status_code == 403


def test_facets_list_only_the_values_in_the_log(db, client, sign_in):
    sign_in(client, db, "auditor")
    gone = User(
        email="gone@pmo.example",
        display_name="Ari Former",
        password_hash="not-a-real-hash",
        role="project_manager",
        is_active=False,
    )
    unused = User(
        email="unused@pmo.example",
        display_name="Uma Unused",
        password_hash="not-a-real-hash",
        role="sponsor",
    )
    db.add_all([gone, unused])
    db.commit()
    _seed(db)
    record_decision(
        db,
        **_fields(
            agent="change_agent",
            trigger="human",
            subject_type="change_request",
            actor_user_id=gone.id,
        ),
    )
    db.commit()

    body = client.get("/api/v1/audit/facets").json()
    assert body["agents"] == ["builder", "change_agent", "reviewer", "triage"]
    assert body["subject_types"] == ["change_request", "issue"]
    assert body["statuses"] == ["error", "ok", "rejected", "skipped"]
    # A deactivated person who took a decision is listed; a person with no row is not.
    assert body["people"] == [{"id": gone.id, "display_name": "Ari Former"}]


def test_hide_sign_ins_leaves_out_login_rows_but_keeps_other_auth_rows(db, client, sign_in):
    sign_in(client, db, "auditor")
    record_decision(db, **_fields(agent="auth", trigger="human", subject_type="login"))
    record_decision(db, **_fields(agent="auth", trigger="human", subject_type="user"))
    record_decision(db, **_fields(agent="risk"))
    db.commit()

    every = client.get("/api/v1/audit").json()
    assert any(item["subject_type"] == "login" for item in every["items"])
    hidden = client.get("/api/v1/audit", params={"hide_sign_ins": True}).json()
    kinds = sorted((item["agent"], item["subject_type"]) for item in hidden["items"])
    assert kinds == [("auth", "user"), ("risk", "issue")]
    assert hidden["total"] == 2


@pytest.mark.parametrize("role", ["sponsor", "project_manager"])
def test_facets_refuse_roles_without_audit_read(db, client, sign_in, role):
    sign_in(client, db, role)
    assert client.get("/api/v1/audit/facets").status_code == 403


# --- Append-only, enforced in the ORM


def _stored_row(db) -> AuditDecision:
    row = record_decision(db, **_fields())
    db.commit()
    return row


def test_an_orm_update_of_an_audit_row_raises(db):
    row = _stored_row(db)
    row.status = "error"
    with pytest.raises(AppendOnlyError):
        db.commit()
    db.rollback()
    assert db.scalar(select(AuditDecision.status)) == "ok"


def test_an_orm_delete_of_an_audit_row_raises(db):
    row = _stored_row(db)
    db.delete(row)
    with pytest.raises(AppendOnlyError):
        db.commit()
    db.rollback()
    assert count_decisions(db) == 1


@pytest.mark.parametrize(
    "statement",
    [
        update(AuditDecision).values(status="error"),
        update(AuditDecision.__table__).values(status="error"),
        delete(AuditDecision),
        delete(AuditDecision.__table__),
    ],
    ids=["orm-update", "table-update", "orm-delete", "table-delete"],
)
def test_bulk_update_or_delete_of_audit_rows_raises(db, statement):
    _stored_row(db)
    with pytest.raises(AppendOnlyError):
        db.execute(statement)
    db.rollback()
    assert db.scalar(select(AuditDecision.status)) == "ok"


def test_the_guard_covers_every_session_including_the_apps(db):
    _stored_row(db)
    with SessionLocal() as other, pytest.raises(AppendOnlyError):
        other.execute(delete(AuditDecision))
    assert count_decisions(db) == 1


def test_bulk_changes_to_other_tables_are_still_allowed(db):
    db.add(User(email="x@pmo.example", display_name="X", password_hash="h", role="auditor"))
    db.commit()
    db.execute(update(User).values(display_name="Y"))
    db.execute(delete(User))
    db.commit()


def test_actor_user_id_references_users():
    (fk,) = AuditDecision.__table__.c.actor_user_id.foreign_keys
    assert fk.target_fullname == "users.id"


def test_current_seed_run_is_the_newest_seed_run_row_and_never_reads_the_audit_table(db):
    from sqlalchemy import event

    from app.audit import current_seed_run
    from app.models import SeedRun

    assert current_seed_run(db) is None
    # An audit row naming a run doesn't make it current: only a seed-run row does.
    record_decision(db, **_fields(action_taken={"seed_run": "a" * 32}))
    db.add_all([SeedRun(run="b" * 32), SeedRun(run="c" * 32)])
    db.flush()
    statements: list[str] = []

    def capture(_conn, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        assert current_seed_run(db) == "c" * 32
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert statements and all("pmo_seed_runs" in s for s in statements)
    assert not any("pmo_audit" in s for s in statements)
