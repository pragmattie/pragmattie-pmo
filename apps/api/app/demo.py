"""The demo on local MySQL (item 10.1): `python -m app.demo reset [--apply]` and `... check`.

`reset` puts the demo back to a clean start: it runs the seed's reset (`python -m app.seed
--reset`, which re-imports PragMattie Sync) and then rotates the demo users' passwords, as
`python -m app.seed users` does. Without `--apply` it only says what it would do. It refuses,
before the database is touched, unless `APP_ENV` is dev, the database host is local (`db`,
`localhost` or `127.0.0.1`) and TLS is off, so it can never wipe a hosted database, and `--apply`
refuses while an orchestrator pass holds an unexpired lease, so it never races a pass. The seed does
all the deleting and writes its own audit rows; this module deletes nothing itself.

The passwords go to `--password-file`, or are printed once when no file is given (refused when
`CI` is set, as the seed refuses). The file must be one the seed accepts (git-ignored and
untracked) or sit in `/app/.demo` in the API container, which has no git: that folder is the
bind mount of the repository's own `.demo/`, which the repository git-ignores.

`check` prints one line per check (pass, warn or fail, with a short reason) and exits 1 when any
fails. It reads the database, the policies, the standards map, the API's health route and the web
app, and the agents' settings. It never prints a secret, a password or a connection URL: an
error is named by its type only, and the Anthropic key by whether it is set.
"""

import argparse
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import func, make_url, select, text
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.orm import Session

from app import policy as policies
from app import seed
from app.audit import not_seeded_history
from app.config import Settings, get_settings
from app.imports.pragmattie_sync.importer import IMPORT_KEY
from app.migrations_filter import VERSION_TABLE
from app.models import AuditDecision, OrchestratorAction, OrchestratorLease, Project, User
from app.models.base import utcnow
from app.models.portfolio import is_imported
from app.orchestrator import ORCHESTRATOR
from app.standards import StandardsError, load_standards

LOCAL_HOSTS = ("db", "localhost", "127.0.0.1")
CONTAINER_DEMO_DIR = Path("/app/.demo")
MYSQL_VERSION = "8.4"
DEFAULT_API_URL = "http://localhost:8000"
DEFAULT_WEB_URL = "http://localhost:5173"
COMPOSE_WEB_URL = "http://web:5173"
HEALTH_PATH = "/api/v1/health"
HTTP_TIMEOUT_SECONDS = 5
ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"

PASS, WARN, FAIL = "pass", "warn", "fail"

RESET_STEPS = (
    "check that APP_ENV is dev, the database host is local, TLS is off and no orchestrator pass "
    "holds its lease",
    "python -m app.seed --reset: clear the seeded portfolio and the orchestrator's work, seed it "
    "again and re-import PragMattie Sync (the seed writes its own audit rows)",
    "python -m app.seed users: give every demo user a new random password, set their roles and "
    "active flags back and clear any lockout",
)


# --- reset


def reset_refusal(settings: Settings) -> str | None:
    """Why `reset` must not run against these settings, or None when it may. Never names the
    host or the URL: only which rule failed."""
    if settings.app_env != "dev":
        return f"APP_ENV is {settings.app_env}, and a reset runs only when it is dev"
    try:
        url = make_url(settings.database_url or "")
    except ArgumentError:
        return "the database URL can't be read"
    if url.host not in LOCAL_HOSTS:
        return f"the database host is not local (it must be one of {', '.join(LOCAL_HOSTS)})"
    if settings.database_ca_cert:
        return "TLS is on (DATABASE_CA_CERT is set), so this looks like a hosted database"
    if any("ssl" in key.lower() for key in url.query):
        return "TLS is on (the database URL asks for ssl), so this looks like a hosted database"
    return None


def check_password_file(path: Path) -> Path:
    """The absolute path, if it sits in the container's `/app/.demo` or the seed accepts it
    (git-ignored and untracked). Any other `.demo` folder, such as one on the host, gets the
    seed's check. Raises `seed.PasswordFileRefused` otherwise."""
    path = Path(os.path.abspath(path))
    if path.parent != CONTAINER_DEMO_DIR:
        return seed.check_password_file(path)
    if not path.parent.is_dir():
        raise seed.PasswordFileRefused(f"the folder {path.parent} does not exist")
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise seed.PasswordFileRefused(f"{path} is not a plain file")
    return path


def lease_refusal() -> str | None:
    """Why `reset --apply` must wait, or None: an orchestrator pass holds an unexpired lease, and
    a reset under it would race the pass. Reads only; never takes or changes the lease."""
    from app.db import SessionLocal

    try:
        with SessionLocal() as db:
            held = db.scalar(
                select(func.max(OrchestratorLease.expires_at)).where(
                    OrchestratorLease.expires_at > utcnow()
                )
            )
    except SQLAlchemyError as exc:  # the type only: a message might hold the URL
        return f"can't read the orchestrator's lease ({type(exc).__name__})"
    if held is None:
        return None
    return (
        f"an orchestrator pass holds its lease until {held:%Y-%m-%d %H:%M} UTC. Stop the "
        "orchestrator (docker compose stop orchestrator) and try again, or wait for the lease "
        "to be released or to expire"
    )


def run_reset(settings: Settings, *, apply: bool, password_file: Path | None) -> int:
    refusal = reset_refusal(settings)
    if refusal:
        print(f"Refused: {refusal}. Nothing was changed.", file=sys.stderr)
        return 2
    if not apply:
        if password_file is not None:
            try:  # the same check the apply makes, without creating the file
                password_file = check_password_file(password_file)
            except seed.PasswordFileRefused as exc:
                print(f"Refused: {exc}. Nothing was changed.", file=sys.stderr)
                return 2
        print("Dry run: nothing was changed. With --apply, reset would:")
        for number, step in enumerate(RESET_STEPS, start=1):
            print(f"  {number}. {step}")
        where = password_file if password_file is not None else "the terminal, once"
        print(f"The new passwords would go to {where}.")
        return 0

    # Every refusal comes before the database is changed, so a refused run changes nothing.
    held = lease_refusal()
    if held:
        print(f"Refused: {held}. Nothing was changed.", file=sys.stderr)
        return 2
    fd, created, path = None, False, None
    if password_file is not None:
        try:
            path = check_password_file(password_file)
            fd, created = seed.open_password_file(path)
        except seed.PasswordFileRefused as exc:
            print(f"Refused: {exc}. Nothing was changed.", file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"Refused: can't open the password file ({exc.strerror}).", file=sys.stderr)
            return 2
    elif os.environ.get("CI"):
        print(
            "Refused: CI is set and CI logs may be public, so passwords are never printed there. "
            "Use --password-file. Nothing was changed.",
            file=sys.stderr,
        )
        return 2

    code = seed.main(["--reset"])
    if code != 0:
        if fd is not None:
            os.close(fd)
            if created:
                path.unlink(missing_ok=True)
        return code
    return seed.write_demo_users(
        fd,
        created,
        path,
        failure="Rotating the passwords failed: {error}.",
        shown="Rotated {count} demo users' passwords. Shown once only.",
        saved="Rotated {count} demo users' passwords; they are in {path}.",
    )


# --- check


def http_status(url: str) -> int:
    """The status of a GET of `url` (http or https only). Raises OSError when nothing answers."""
    if not url.lower().startswith(("http://", "https://")):
        raise OSError("not an http URL")
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


@dataclass
class Context:
    settings: Settings
    db: Session | None
    api_url: str = DEFAULT_API_URL
    web_url: str = DEFAULT_WEB_URL
    # Returns the HTTP status for a GET of the URL; raises OSError when nothing answers.
    fetch: Callable[[str], int] = http_status
    db_ok: bool = False


@dataclass(frozen=True)
class Line:
    status: str
    name: str
    reason: str

    def __str__(self) -> str:
        return f"{self.status.upper():<4}  {self.name}: {self.reason}"


Outcome = tuple[str, str]


def check_database(ctx: Context) -> Outcome:
    if ctx.db is None:
        return FAIL, "no database session"
    if ctx.db.get_bind().dialect.name == "sqlite":
        version = ctx.db.scalar(text("select sqlite_version()"))
        ctx.db_ok = True
        return WARN, f"answers, but it is SQLite {version}; the demo runs on MySQL {MYSQL_VERSION}"
    version = str(ctx.db.scalar(text("select version()")))
    ctx.db_ok = True
    if version == MYSQL_VERSION or version.startswith(f"{MYSQL_VERSION}."):
        return PASS, f"answers: MySQL {version}"
    return FAIL, f"answers, but it is version {version}; the demo needs MySQL {MYSQL_VERSION}"


def check_migrations(ctx: Context) -> Outcome:
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    heads = set(ScriptDirectory.from_config(Config(str(ALEMBIC_INI))).get_heads())
    migration = MigrationContext.configure(
        ctx.db.connection(), opts={"version_table": VERSION_TABLE}
    )
    current = set(migration.get_current_heads())
    if current == heads:
        return PASS, f"at head ({', '.join(sorted(heads))})"
    found = ", ".join(sorted(current)) or "none"
    return FAIL, f"at {found}, not head ({', '.join(sorted(heads))}): run alembic upgrade head"


# The loader's own getters, which the app uses: they read the configured policies directory.
POLICY_GETTERS: tuple[tuple[str, Callable[[], object]], ...] = (
    ("tiers, risk, gates and approvers", policies.get_policies),
    ("autonomy", policies.get_autonomy),
    ("changes", policies.get_changes),
    ("reporting", policies.get_reporting),
)


def check_policies(ctx: Context) -> Outcome:
    for name, get in POLICY_GETTERS:
        get.cache_clear()  # read the files as they are now, not as first loaded
        try:
            get()
        except policies.PolicyError as exc:
            return FAIL, f"{name}: {exc}"
    return PASS, "gates, autonomy, changes, reporting, risk and tiers load"


def check_standards(ctx: Context) -> Outcome:
    try:
        found = load_standards(ctx.settings.standards_map_path)
    except StandardsError as exc:
        return FAIL, str(exc)
    return PASS, f"loads, {len(found.features)} features"


def check_portfolio(ctx: Context) -> Outcome:
    keys = [values["seed_key"] for values in seed.PROJECTS]
    stages = dict(
        ctx.db.execute(
            select(Project.seed_key, Project.stage).where(Project.seed_key.in_(keys))
        ).all()
    )
    missing = [key for key in keys if key not in stages]
    if missing:
        return FAIL, f"{len(missing)} of {len(keys)} seeded projects missing: run the reset"
    moved = [v["seed_key"] for v in seed.PROJECTS if stages[v["seed_key"]] != v["stage"]]
    if moved:
        return (
            WARN,
            f"{len(moved)} seeded projects have moved stage since the seed: reset if needed",
        )
    wanted = sorted({values["stage"] for values in seed.PROJECTS})
    return PASS, f"{len(keys)} seeded projects, stages {', '.join(wanted)}"


def check_pragmattie_sync(ctx: Context) -> Outcome:
    project = ctx.db.scalar(select(Project).where(Project.import_key == IMPORT_KEY))
    if project is None:
        return FAIL, "not imported: run the reset"
    if not is_imported(project):
        return FAIL, "there, but not marked imported, so not read-only"
    return PASS, f"imported and read-only, stage {project.stage}"


def check_users(ctx: Context) -> Outcome:
    wanted = seed.demo_users()
    emails = [values["email"] for values in wanted]
    users = {u.email: u for u in ctx.db.scalars(select(User).where(User.email.in_(emails)))}
    now = utcnow()
    missing, inactive, locked = [], [], []
    for values in wanted:
        user = users.get(values["email"])
        if user is None:
            missing.append(values["key"])
        elif seed.seeded_active(values["role"]) and not user.is_active:
            inactive.append(values["key"])
        elif user.locked_until is not None and user.locked_until > now:
            locked.append(values["key"])
    problems = [
        f"{label}: {', '.join(keys)}"
        for label, keys in (("missing", missing), ("inactive", inactive), ("locked out", locked))
        if keys
    ]
    if problems:
        return FAIL, "; ".join(problems) + ": run the reset"
    active = sum(1 for values in wanted if seed.seeded_active(values["role"]))
    return PASS, f"{active} active and none locked out"


def _answers(ctx: Context, url: str, what: str) -> Outcome:
    try:
        status = ctx.fetch(url)
    except OSError as exc:
        return FAIL, f"{what} does not answer ({type(exc).__name__})"
    if 200 <= status < 300:
        return PASS, f"{what} answers (HTTP {status})"
    return FAIL, f"{what} answered HTTP {status}"


def check_api(ctx: Context) -> Outcome:
    return _answers(ctx, ctx.api_url.rstrip("/") + HEALTH_PATH, f"GET {HEALTH_PATH}")


def check_web(ctx: Context) -> Outcome:
    return _answers(ctx, ctx.web_url, "the web app")


def check_agent_mode(ctx: Context) -> Outcome:
    mode = ctx.settings.agent_mode
    if mode == "off":
        return WARN, "off: the agents won't act live"
    return PASS, mode


def check_orchestrator_mode(ctx: Context) -> Outcome:
    mode = ctx.settings.orchestrator_mode
    if mode == "off":
        return WARN, "off: the orchestrator won't act live"
    return PASS, mode


def check_anthropic_key(ctx: Context) -> Outcome:
    # Presence only: the value is never read into the output.
    if ctx.settings.anthropic_api_key:
        return PASS, "set"
    live = ctx.settings.agent_mode != "off" or ctx.settings.orchestrator_mode != "off"
    if live:
        return FAIL, "not set, but the agents are on: they can't call Claude"
    return WARN, "not set: the agents can't call Claude"


def check_daily_cap(ctx: Context) -> Outcome:
    cap = ctx.settings.orchestrator_daily_cap_usd
    if cap <= 0:
        return WARN, "US$0.00 a day: no agent run fits under it"
    return PASS, f"US${cap:.2f} a day"


def check_last_pass(ctx: Context) -> Outcome:
    """The newest of the lease's last release, the actions and the orchestrator's audit rows, so
    a pass that found nothing to do still counts. A lease counts only once released or expired:
    one still held may belong to a pass that crashed, so it says nothing about when one ran."""
    lease = ctx.db.scalar(
        select(func.max(OrchestratorLease.expires_at)).where(
            OrchestratorLease.expires_at <= utcnow()
        )
    )
    action = ctx.db.scalar(select(func.max(OrchestratorAction.updated_at)))
    audit = ctx.db.scalar(
        select(func.max(AuditDecision.created_at)).where(
            AuditDecision.agent == ORCHESTRATOR, not_seeded_history()
        )
    )
    found = [at for at in (lease, action, audit) if isinstance(at, datetime)]
    if not found:
        return WARN, "never ran"
    return PASS, f"last ran {max(found):%Y-%m-%d %H:%M} UTC"


@dataclass(frozen=True)
class Check:
    name: str
    run: Callable[[Context], Outcome]
    needs_db: bool = True


CHECKS: tuple[Check, ...] = (
    Check("database", check_database),
    Check("migrations", check_migrations),
    Check("policies", check_policies, needs_db=False),
    Check("standards map", check_standards, needs_db=False),
    Check("seeded portfolio", check_portfolio),
    Check("PragMattie Sync", check_pragmattie_sync),
    Check("demo users", check_users),
    Check("API", check_api, needs_db=False),
    Check("web app", check_web, needs_db=False),
    Check("AGENT_MODE", check_agent_mode, needs_db=False),
    Check("ORCHESTRATOR_MODE", check_orchestrator_mode, needs_db=False),
    Check("Anthropic key", check_anthropic_key, needs_db=False),
    Check("daily cap", check_daily_cap, needs_db=False),
    Check("orchestrator", check_last_pass),
)


def run_checks(ctx: Context) -> list[Line]:
    lines = []
    for check in CHECKS:
        if check.needs_db and check.run is not check_database and not ctx.db_ok:
            lines.append(Line(FAIL, check.name, "not checked: the database did not answer"))
            continue
        try:
            status, reason = check.run(ctx)
        except SQLAlchemyError as exc:
            if ctx.db is not None:
                ctx.db.rollback()
            status, reason = FAIL, f"database error ({type(exc).__name__})"
        except Exception as exc:  # one line per check, whatever goes wrong
            # The type only: a message might hold a URL or a secret.
            status, reason = FAIL, f"the check stopped ({type(exc).__name__})"
        lines.append(Line(status, check.name, reason))
    return lines


def default_web_url(settings: Settings) -> str:
    """The web app's URL for `check` when `--web-url` is not given: `http://web:5173` when
    `APP_ENV` is dev and the database host is `db` (so `check` runs inside Docker Compose, where
    localhost is the API's own container), and `http://localhost:5173` otherwise (item 11.10)."""
    if settings.app_env != "dev":
        return DEFAULT_WEB_URL
    try:
        host = make_url(settings.database_url or "").host
    except ArgumentError:
        return DEFAULT_WEB_URL
    return COMPOSE_WEB_URL if host == "db" else DEFAULT_WEB_URL


def run_check(settings: Settings, api_url: str, web_url: str) -> int:
    from app.db import SessionLocal

    with SessionLocal() as db:
        ctx = Context(settings, db, api_url, web_url, fetch=http_status)
        lines = run_checks(ctx)
    for line in lines:
        print(line)
    failed = sum(1 for line in lines if line.status == FAIL)
    warned = sum(1 for line in lines if line.status == WARN)
    print(f"{len(lines)} checks: {failed} failed, {warned} warned.")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.demo", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    reset = commands.add_parser("reset", help="put the demo back to a clean start (dry run)")
    reset.add_argument("--apply", action="store_true", help="do it, rather than say what it does")
    reset.add_argument(
        "--password-file",
        type=Path,
        metavar="PATH",
        help="write the new passwords here (a git-ignored file, or one in /app/.demo)",
    )
    check = commands.add_parser("check", help="say whether the demo is ready to run")
    check.add_argument("--api-url", default=DEFAULT_API_URL, help="the API's base URL")
    check.add_argument(
        "--web-url",
        help=(
            f"the web app's URL (default: {COMPOSE_WEB_URL} when APP_ENV is dev and the database "
            f"host is db, as inside Docker Compose; otherwise {DEFAULT_WEB_URL})"
        ),
    )
    args = parser.parse_args(argv)

    try:
        settings = get_settings()
    except ValidationError as exc:
        messages = "; ".join(error["msg"] for error in exc.errors(include_input=False))
        print(f"Settings are incomplete: {messages}", file=sys.stderr)
        return 2
    if args.command == "reset":
        return run_reset(settings, apply=args.apply, password_file=args.password_file)
    return run_check(settings, args.api_url, args.web_url or default_web_url(settings))


if __name__ == "__main__":
    sys.exit(main())
