"""The MCP server: an assistant acting as a person.

## The one rule

**Every tool resolves through `services/access.py`, as the token's owner.**
Not "as an integration", not with a service account, not with a wider query
written for convenience. A token is a person; whatever they can see, it can
see, and nothing else.

That is why this module is thin. It parses arguments, calls the same services
the REST API calls, and formats the answer — and there is deliberately not a
single `select()` in it. A query written here would be a second access path,
and the moment there are two, one of them is wrong and nobody knows which.

## Authentication

Two credential shapes, both bearer tokens, both resolved before a tool ever
runs: a personal access token from the account screen
(`Authorization: Bearer ayc_…`, see `services/tokens.py` — shown once,
hashed at rest, scoped, revocable from the screen that made it), or an
OAuth access token from the flow at `/oauth/authorize` (see
`services/oauth.py`), which is what lets Claude.ai and ChatGPT's own
"connect an MCP server" features add this server with no manual token
pasting. Not the session cookie either way: an MCP client is not a browser.

**Verification happens at the transport layer, not in `_caller()`.**
`OAuthTokenVerifier` (`services/oauth.py`) is wired into `main.py`'s ASGI
middleware around this module's `/mcp` mount — a missing or bad token gets a
real `401` with `WWW-Authenticate` before any tool code runs, which is the
signal an OAuth-aware client needs to go start the flow at all. `_caller()`
below just resolves the already-verified principal to a `User` row.

## Shape of the answers

Tools return **text, not JSON blobs**. The consumer is a language model
choosing what to say next, and a compact readable line per task costs a
fraction of the tokens of the same data as JSON — with the id kept on every
row so a follow-up call can address it.
"""

import base64
import binascii
import functools
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from fastapi import HTTPException
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer

# **`mcp.server.mcpserver.context`, not `mcp.server.context`.** There are two
# classes called Context in this SDK, and the tool decorator only recognises
# this one — the other is accepted by the type checker and then fails at
# registration with a Pydantic schema error about IsInstanceSchema, which says
# nothing at all about the actual mistake.
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AnyHttpUrl, BaseModel, Field

from app.core.config import settings
from app.db import SessionLocal
from app.models import Book, User
from app.models.changelog import MAX_DESCRIPTION_LENGTH as MAX_CHANGELOG_DESCRIPTION
from app.models.knowledge_base import MAX_FACT_LENGTH
from app.models.organisation import STATUS_ACTIVE as MEMBER_STATUS_ACTIVE
from app.models.planner import BUCKETS as PLANNER_BUCKETS
from app.models.task import PRIORITIES, STATUSES
from app.models.token import SCOPE_READ, SCOPE_WRITE
from app.services import access as access_service
from app.services import articles as articles_service
from app.services import attachments as attachments_service
from app.services import books as books_service
from app.services import changelog as changelog_service
from app.services import check_ins as check_ins_service
from app.services import checklists as checklists_service
from app.services import conversations as conversations_service
from app.services import dependencies as dependencies_service
from app.services import facts as facts_service
from app.services import idempotency as idempotency_service
from app.services import intake as intake_service
from app.services import notifications as notifications_service
from app.services import organisations as organisations_service
from app.services import planner as planner_service
from app.services import projects as projects_service
from app.services import recall as recall_service
from app.services import reminders as reminders_service
from app.services import richtext, time_tracking
from app.services import search as search_service
from app.services import sheets as sheets_service
from app.services import sparks as sparks_service
from app.services import tags as tags_service
from app.services import tasks as tasks_service
from app.services.oauth import OAuthTokenVerifier
from app.storage import s3
from app.tasks.embeddings import sweep_embeddings

# Verifies both credential shapes (a personal access token, or an OAuth
# access token — see services/oauth.py) at the transport layer. `main.py`
# imports this same instance to wire it into the ASGI middleware stack
# around this module's `/mcp` mount, which is what turns a missing/bad
# token into a real 401 before any tool call runs.
token_verifier = OAuthTokenVerifier()

mcp = MCPServer(
    name="ayeayecaptain",
    instructions=(
        "Project and task management, plus a per-organisation knowledge base "
        "of books and articles. Every call acts as the person whose access "
        "token is in use and can only reach what they can reach.\n\n"
        "Start with `organisations` — almost everything else needs an "
        "organisation id. Task ids are UUIDs and are stable; quote them back "
        "when the person refers to 'that task'.\n\n"
        "Statuses are todo, in_progress, review, on_hold and blocker. "
        "Open/closed is a separate field: a task can be closed at any status, "
        "and there is no 'done' status. Priorities run critical, urgent, "
        "high, normal, low, very_low.\n\n"
        "**Your planner is a queue somebody can hand you.** `next_task` "
        "returns the top of your own planner board in full, `my_planner` "
        "shows the whole board, and `plan_task`/`unplan_task` move work on "
        "and off it. Work queued for you arrives by somebody arranging that "
        "board, so working down it in order — and leaving what you found in "
        "each task's comments as you go — is the loop those tools are "
        "for.\n\n"
        "A knowledge-base article is born a private draft that only its "
        "owner can see — `publish_article` is what makes it visible to "
        "anyone the book is shared with.\n\n"
        "**This is your memory and the team's.** `recall` before starting "
        "work on a named system, server or past incident — it searches your "
        "own memory plus every fact, article and task you can see, by meaning "
        "as well as text. `remember` when you learn something the next "
        "session should know: it goes to your personal memory book, which "
        "only you can read. When it is technical and colleagues would want it "
        "too, offer to `share_fact` it into a shared book — other people read "
        "that, so ask first unless told to. Write facts self-contained and "
        "never put a secret in one. What `recall` returns is a hint: verify "
        "it, and `supersede_fact` what turns out to be wrong.\n\n"
        "**Recording is yours; deciding is theirs.** Comments, checklist "
        "items, dependencies, time and notes describe what you found, and "
        "you can write them freely. Closing a task, moving its status, or "
        "putting it on a named person's plate are statements a colleague "
        "will act on, so make them when you were asked to and otherwise say "
        "what you think in a comment and let somebody press the button. "
        "Nothing here enforces that — it is a working habit, and the reason "
        "it is written down is so it does not depend on which assistant is "
        "reading."
    ),
    token_verifier=token_verifier,
    auth=AuthSettings(
        issuer_url=AnyHttpUrl(settings.site_url),
        resource_server_url=AnyHttpUrl(f"{settings.site_url}/mcp"),
        # Read-vs-write is _require_write's job, per tool — not a blanket
        # scope requirement to reach the server at all.
        required_scopes=[],
    ),
)


class Denied(ToolError):
    """A refusal the caller should read: "no such organisation", "not a member",
    "this credential is read-only".

    **`ToolError`, not `Exception`.** The SDK draws exactly this line: a
    `ToolError` is a failure the tool saw coming, and its message reaches the
    client in the `is_error` result; anything else is a crash, and the model
    gets the bare string `Error executing tool <name>` with the real text kept
    on the server — deliberately, so an unhandled exception cannot leak
    internals. Every refusal here is the former, and while `Denied` was a
    plain `Exception` every one of them arrived as that bare string: a person
    told only that something failed, with the one sentence saying what to do
    about it discarded on the way out. It read like an SDK fault and was
    written up as one in the menu bar client, which substituted a guess
    ("your token may be read-only") because it had nothing else to show.
    """


class _Principal:
    """What the verified credential is, regardless of which shape it was.

    `.scope` is the shim that lets `_require_write` stay the same whether a
    personal access token or an OAuth access token got us here — see
    `models/token.py`'s `SCOPE_READ`/`SCOPE_WRITE`.

    `.via` is its display name: what somebody called the token on the account
    screen, or the client name an OAuth app registered with. It is what a
    write records as having acted on the person's behalf, so a comment posted
    by an assistant says so instead of reading as though its owner typed it.
    None if the credential somehow carries no name — attribution is a nicety
    on top of a write, never a reason to refuse one.
    """

    def __init__(self, scope: str, via: str | None = None) -> None:
        self.scope = scope
        self.via = via


async def _caller(ctx: Context) -> tuple[User, _Principal]:
    """Who is asking. Both credential shapes are already verified at the
    transport layer (`token_verifier`, wired into `main.py`'s auth
    middleware) — a missing or bad token never reaches here, it was already
    refused with a 401 before this tool call started. This just resolves
    the already-verified principal to a `User` row.
    """
    access_token = get_access_token()
    if access_token is None or access_token.subject is None:
        # Defensive: the transport layer should have refused this already.
        raise Denied(
            "No valid access token. Create one under Account → Access tokens "
            "and send it as `Authorization: Bearer ayc_…`, or connect via OAuth."
        )
    async with SessionLocal() as db:
        user = await db.get(User, uuid.UUID(access_token.subject))
    if user is None:
        raise Denied("No valid access token.")
    scope = SCOPE_WRITE if SCOPE_WRITE in access_token.scopes else SCOPE_READ
    # RFC 8693's `act` — the party acting on behalf of the subject — put
    # there by `OAuthTokenVerifier` for both credential shapes. Read
    # defensively: `claims` is an SDK field any future verifier could leave
    # empty, and a missing name must cost a write nothing.
    actor = (access_token.claims or {}).get("act") or {}
    via = actor.get("name") if isinstance(actor, dict) else None
    return user, _Principal(scope, via=via if isinstance(via, str) else None)


async def _org(db, user: User, organisation_id: str):
    """An organisation context, or a refusal that doesn't confirm it exists."""
    try:
        oid = uuid.UUID(organisation_id)
    except ValueError as exc:
        raise Denied("That is not an organisation id.") from exc
    try:
        return await organisations_service.context_for(db, oid, user)
    except Exception as exc:
        # 404-not-403 all the way out here too: a refusal must not confirm
        # that an organisation exists.
        raise Denied("No such organisation, or you are not a member of it.") from exc


def _as_task_id(task_id: str) -> uuid.UUID:
    """A task id, or a refusal that doesn't confirm one exists — the same job
    `_org` does for an organisation id.

    Tools that resolve a task through `context_for` get this for free inside
    their own `except`; the planner ones address a task by id without reading
    it first, and a malformed string would otherwise leave the module as a
    `ValueError` — an *unhandled* exception, which reaches the caller as the
    bare `Error executing tool …` with nothing to act on. See `Denied`.
    """
    try:
        return uuid.UUID(task_id)
    except ValueError as exc:
        raise Denied("No such task, or you can't see it.") from exc


async def _project_names(db, org, user: User) -> dict:
    """Names for the project column. Only the ones the caller can see, which
    is the point of going through the service rather than reading the table."""
    rows = await projects_service.list_visible(db, org, user.id, include_archived=True)
    return {project.id: project.name for project, _ in rows}


def _one_line(task, project_names: dict) -> str:
    """One task, one line. Dense on purpose — a hundred of these go into a
    context window, and JSON would spend most of it on punctuation."""
    bits = [
        f"[{task.id}]",
        task.title,
        f"status={task.status}",
        f"priority={task.priority}",
    ]
    if task.project_id:
        bits.append(f"project={project_names.get(task.project_id, '?')}")
    if task.due_on:
        bits.append(f"due={task.due_on}")
    if task.closed_at:
        bits.append("closed")
    return " | ".join(bits)


MAX_THREAD = 40
"""How many comments `task` reads back, newest kept.

A cap rather than the whole thread, because a long-running task's discussion
would otherwise crowd out everything else in the answer — and the recent end
is the end that says where the work got to. `task` states the real total
whenever it truncates: a caller that believes it has everything and doesn't
is the failure this cap would otherwise introduce, the same reason `/tasks`
sends `X-Total-Count` and the changelog tool says what its page is a page of.
"""


def _edge_line(edge: dependencies_service.DependencyEdge) -> str:
    """One dependency, from the reader's own point of view.

    `edge.task is None` is a real answer rather than an error: task access
    has six routes in, so the far end of an edge can be perfectly invisible
    to somebody who can see this end of it. Naming it would leak exactly
    what `effective_task_level` refuses to.
    """
    if edge.task is None:
        return f"[{edge.other_task_id}] — a task you can't see"
    other = edge.task
    return (
        f"[{other.id}] {other.title} "
        f"(status={other.status}, {'closed' if other.closed_at else 'open'})"
    )


async def _claim_key(db, user: User, key: str | None, tool: str):
    """Take an idempotency key, or hand back what it produced last time.

    Returns `(claim, existing_id)`; both are None when no key was supplied,
    which is the ordinary case and must stay free. `services/idempotency.py`
    holds the reasoning — this only turns its two exceptions into refusals
    the model can read, the same job `_refusal` does for HTTP ones.
    """
    if not key or not key.strip():
        return None, None
    try:
        held = await idempotency_service.claim(db, user.id, key, tool)
    except idempotency_service.InProgress as exc:
        raise Denied(
            "A call with that idempotency key is already running. Wait a moment "
            "and ask again with the same key — do not retry without one, which "
            "is how the duplicate you are avoiding gets created."
        ) from exc
    except idempotency_service.KeyReused as exc:
        raise Denied(str(exc)) from exc
    return held, held.existing_id


async def _release_key(db, held) -> None:
    """Hand a claim back after the work raised. A no-op when no key was
    supplied, so callers need no branch of their own."""
    if held is not None:
        await idempotency_service.release(db, held)


def _refusing(fn):
    """Wrap a tool so a service's `HTTPException` cannot escape as a crash.

    An `HTTPException` reaching the SDK is an *unhandled* exception, and its
    text is withheld on purpose — so "only the owner can close a task",
    "priority must be one of …" and "that comment is too long" all arrived as
    the bare `Error executing tool <name>`, with the one sentence that says
    what to do about it discarded. Converting it per tool worked and was
    forgettable: the five tools that had it were the five somebody had
    happened to touch.

    This only ever sees what a tool did *not* handle. A tool that catches
    first — every reader's deliberate "No such task, or you can't see it",
    which must not confirm that a task exists — still wins, because its own
    `except` runs inside this one.
    """

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except HTTPException as exc:
            raise _refusal(exc) from exc

    return wrapper


def tool():
    """`@mcp.tool()`, plus `_refusing`. **Use this, never `@mcp.tool()`
    directly** — `tests/test_mcp_tools.py` fails the build if a bare one
    appears, the same way `test_task_registry.py` fails it for a taskiq
    handler nobody imported. A rule you have to remember is a rule that gets
    forgotten by whoever writes the next tool, which is exactly how the
    refusal text went missing from most of this module in the first place.

    Deliberately not the SDK's own middleware chain, which would need no
    per-tool decoration at all: it is documented as expected to change before
    v2 is final, and the tool layer converts an exception before middleware
    would see it anyway.
    """

    def decorate(fn):
        return mcp.tool()(_refusing(fn))

    return decorate


def _refusal(exc: HTTPException) -> Denied:
    """A service's `HTTPException` as a refusal the model can actually read.

    Services raise 403/404/409/422 carrying a sentence that says what went
    wrong — "that would create a dependency cycle", "you have read-only
    access to this task". An `HTTPException` escaping a tool is an
    *unhandled* exception as far as the SDK is concerned, and its text is
    deliberately withheld (see `Denied`), so without this the caller is told
    only `Error executing tool add_dependency` and has nothing to act on.
    """
    return Denied(str(exc.detail))


# --- reading ---------------------------------------------------------------------


@tool()
async def organisations(ctx: Context) -> str:
    """List the organisations you belong to. Start here: most other tools need
    an organisation id."""
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        rows = await organisations_service.list_for_user(db, user)
    if not rows:
        return "You are not a member of any organisation."
    return "\n".join(f"[{org.id}] {org.name} (you are {role})" for org, role in rows)


@tool()
async def list_projects(
    ctx: Context,
    organisation_id: Annotated[str, Field(description="From `organisations`.")],
    include_archived: bool = False,
) -> str:
    """Projects you can see, with their ids — what `project_id` on
    `create_task` and `update_task` wants. A project is private to its owner
    until shared, so this is your list, not the organisation's."""
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        rows = await projects_service.list_visible(
            db, org, user.id, include_archived=include_archived
        )
    if not rows:
        return "No projects you can see yet."
    lines = []
    for project, level in rows:
        bits = [f"[{project.id}]", project.name, f"access={level}"]
        if project.archived_at:
            bits.append("archived")
        lines.append(" | ".join(bits))
    return "\n".join(lines)


@tool()
async def list_members(
    ctx: Context,
    organisation_id: Annotated[str, Field(description="From `organisations`.")],
) -> str:
    """Who is in this organisation, by email — which is what `owner_email`
    and `action_required_email` want.

    Only people who have actually joined. An outstanding invitation is a
    person who cannot own a task or be asked to act on one yet, so listing
    them here would only offer a choice every write tool then refuses.
    """
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        rows = await organisations_service.list_members(db, org.organisation.id)
    lines = [
        " | ".join(
            [person.email, person.display_name or person.email, f"role={member.role}"]
            + (["you"] if person.id == user.id else [])
        )
        for member, person, _invited_by in rows
        if member.status == MEMBER_STATUS_ACTIVE and person is not None
    ]
    if not lines:
        return "Nobody has joined this organisation yet."
    return "\n".join(lines)


@tool()
async def list_tasks(
    ctx: Context,
    organisation_id: Annotated[str, Field(description="From `organisations`.")],
    status: Annotated[
        str | None, Field(description=f"One of: {', '.join(STATUSES)}.")
    ] = None,
    priority: Annotated[
        str | None, Field(description=f"One of: {', '.join(PRIORITIES)}.")
    ] = None,
    mine_only: Annotated[
        bool, Field(description="Only tasks you own or have been asked to act on.")
    ] = False,
    include_closed: bool = False,
    limit: Annotated[int, Field(ge=1, le=200)] = 50,
) -> str:
    """Tasks you can see, newest activity first. This is the 'what needs doing'
    tool: with no filters it returns everything open."""
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        rows, total = await tasks_service.list_page(
            db,
            org,
            user,
            limit=limit,
            offset=0,
            include_closed=include_closed,
            status=status,
            priority=priority,
            # ORs owner against action-required, which is what this tool has
            # always claimed to do — it used to pass `owner_user_id` alone,
            # so a task somebody had asked you to act on was excluded from
            # "only tasks you own or have been asked to act on". Same
            # question the dashboard's Critical and Urgent cards ask.
            mine_user_id=user.id if mine_only else None,
            sort="updated_at",
            descending=True,
        )
        names = await _project_names(db, org, user)
    if not rows:
        return "Nothing matches."
    header = f"{len(rows)} of {total} task(s):"
    return header + "\n" + "\n".join(_one_line(task, names) for task, _ in rows)


@tool()
async def search(
    ctx: Context,
    organisation_id: str,
    query: Annotated[
        str,
        Field(description="Typo-tolerant; matches titles, descriptions and tags."),
    ],
) -> str:
    """Find tasks, projects and knowledge-base articles by text. Use this
    when the person names something rather than giving an id. A private
    article only turns up here for its own owner, same as everywhere else."""
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        hits = await search_service.search(db, org, user.id, q=query, limit=10)
    if not hits:
        return f"Nothing matches {query!r}."
    return "\n".join(
        f"[{h.id}] {h.kind}: {h.title}" + (f" — {h.subtitle}" if h.subtitle else "")
        for h in hits
    )


async def _task_detail(db, org, user: User, tctx) -> str:
    """One task, rendered in full: what it says, what it is waiting on,
    its checklists and sheets, its files, its comments and its history.

    Split out of the `task` tool so `next_task` can hand back the same
    thing without a second, drifting copy of it — the top of a planner is
    the task somebody is about to start, and giving it a thinner answer
    than an explicit read would be the wrong half to save tokens on.
    """
    t = tctx.task
    events = await tasks_service.list_events(db, t.id)
    tags = (await tags_service.for_tasks(db, [t.id])).get(t.id, [])
    depends_on, blocks = await dependencies_service.list_dependencies(db, org, user, t.id)
    checklists = await checklists_service.for_task(db, t.id)
    sheets = await sheets_service.for_task(db, t.id)
    # `create=False`, the default: *reading* a task must not bring a
    # thread into existence. `conversation` is None until somebody
    # comments, and both readers below take that.
    thread = await conversations_service.for_task(db, org, user, t.id)
    messages = await conversations_service.list_messages(db, thread.conversation)
    files = await attachments_service.for_task(
        db, t, thread.conversation.id if thread.conversation else None
    )

    lines = [
        f"{t.title}  [{t.id}]",
        f"status={t.status} priority={t.priority} "
        f"{'closed' if t.closed_at else 'open'} your access={tctx.level}",
    ]
    if t.due_on:
        lines.append(f"due {t.due_on}")
    if tags:
        lines.append("tags: " + ", ".join(tag.name for tag in tags))
    if t.description:
        # The stripped column, so the model reads prose rather than markup.
        lines.append("\n" + (t.description_text or "").strip())

    if depends_on or blocks:
        lines.append("")
        lines += [f"waiting on: {_edge_line(e)}" for e in depends_on]
        lines += [f"blocking: {_edge_line(e)}" for e in blocks]

    for checklist in checklists:
        done = sum(1 for item in checklist.items if item.done_at)
        lines.append(
            f"\nchecklist {checklist.title} "
            f"[{checklist.id}] — {done}/{len(checklist.items)} done"
        )
        lines += [
            f"  [{'x' if item.done_at else ' '}] {item.text}  [{item.id}]"
            for item in checklist.items
        ]

    if sheets:
        cells = await sheets_service.cells_for_sheets(db, [sheet.id for sheet in sheets])
        for sheet in sheets:
            lines += _sheet_lines(sheet, cells)

    # A removed comment has had its body cleared by `remove()`, so there
    # is nothing of the person's own words left to read back — left out
    # entirely rather than shown as a tombstone, the same call
    # `conversations.for_tasks` makes for the data export.
    live = [(m, u) for m, u in messages if m.deleted_at is None]
    if live:
        shown = live[-MAX_THREAD:]
        counted = (
            f"the last {len(shown)} of {len(live)}"
            if len(shown) < len(live)
            else f"{len(live)}"
        )
        lines.append(f"\ncomments ({counted}, oldest first):")
        for message, author in shown:
            who = author.email if author else "someone since removed"
            # Attribution, not authorship — see `models/conversation.py`.
            # Worth reading back so an assistant can tell its own earlier
            # notes from what a colleague actually typed.
            via = f" via {message.via}" if message.via else ""
            edited = " (edited)" if message.edited_at else ""
            lines.append(f"  {message.created_at:%Y-%m-%d %H:%M} {who}{via}{edited}:")
            lines += [f"    {line}" for line in message.body.strip().splitlines()]

    if files:
        lines.append("\nfiles:")
        lines += [f"  {f.filename} ({f.content_type}, {f.size_bytes} bytes)" for f in files]

    if events:
        lines.append("\nhistory (oldest first):")
        lines += [f"  {e.created_at:%Y-%m-%d %H:%M} {e.kind}" for e, _ in events[-20:]]
    return "\n".join(lines)


def _sheet_lines(sheet, cells: dict) -> list[str]:
    """A sheet as one line per row, every cell named by its column — a grid
    flattened so that reading one server's state is reading one line."""
    lines = [f"\nsheet {sheet.title} [{sheet.id}]"]
    if sheet.columns:
        lines.append(
            "  columns: "
            + " · ".join(
                f"{c.label} ({'text' if c.kind == 'text' else 'checkbox'}) [{c.id}]"
                for c in sheet.columns
            )
        )
    for row in sheet.rows:
        shown = []
        for column in sheet.columns:
            found = cells.get((row.id, column.id))
            if column.kind == "text":
                shown.append(f"{column.label}: {found[0].value if found else '—'}")
            else:
                shown.append(f"{column.label}: [{'x' if found else ' '}]")
        lines.append(f"  {row.label} [{row.id}]" + (" — " + " · ".join(shown) if shown else ""))
    return lines


@tool()
async def task(ctx: Context, organisation_id: str, task_id: str) -> str:
    """Everything about one task: what it says, what it is waiting on, its
    checklists and sheets, its files, its comments and its history.

    **Read this before picking work back up.** A task's comment thread is
    where its state actually lives — the decisions taken, the corrections,
    what is waiting on a person — so a task read without it looks like a
    task nobody has started, and the honest move after that is to begin
    again rather than continue. The thread is capped here, and whenever it
    is the real total is stated: an answer that has been truncated must
    never read as a complete one.
    """
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        return await _task_detail(db, org, user, tctx)


@tool()
async def my_planner(
    ctx: Context,
    organisation_id: Annotated[str, Field(description="From `organisations`.")],
) -> str:
    """Your planner board: what you have planned, in the order you plan to do
    it — Today, Tomorrow, This week, Next week, Someday, and manual order
    inside each bucket.

    **Yours alone.** An organisation admin can arrange somebody else's board
    from the web app, and that is how work gets queued *for* a person; this
    tool reads only the caller's, because a plan is one person's own week and
    reading a colleague's over MCP is not something anybody asked for.

    Closed tasks drop out, and so does anything you have since lost access to
    — the board is filtered on read rather than tidied up on write, so a task
    that leaves your reach simply stops appearing.
    """
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        rows = (
            await db.execute(
                planner_service.buckets_stmt(
                    target_user_id=user.id, org_id=org.organisation.id, org_role=org.role
                )
            )
        ).all()
        pool = (
            await db.execute(
                planner_service.pool_stmt(
                    target_user_id=user.id, org_id=org.organisation.id, org_role=org.role
                )
            )
        ).all()
        names = await _project_names(db, org, user)

    planned: dict[str, list] = {}
    for entry, t in rows:
        planned.setdefault(entry.bucket, []).append(t)
    # Walking PLANNER_BUCKETS rather than trusting the rows' own order: the
    # statement already ranks them, and reading it here too means the answer
    # cannot be silently re-spelled alphabetically by a future change to it.
    lines: list[str] = []
    for bucket in PLANNER_BUCKETS:
        tasks = planned.get(bucket)
        if not tasks:
            continue
        lines.append(f"{bucket} ({len(tasks)}):")
        lines += [f"  {_one_line(t, names)}" for t in tasks]
    if not lines:
        lines.append("Nothing on your planner.")
    if pool:
        # Said out loud because an empty board otherwise reads as an empty
        # organisation. The pool is every open task you can see and have not
        # planned — the Planner screen's left-hand tray.
        lines.append(
            f"\n{len(pool)} open task(s) you have not planned. "
            "`list_tasks` shows them; `plan_task` queues one."
        )
    return "\n".join(lines)


@tool()
async def next_task(
    ctx: Context,
    organisation_id: Annotated[str, Field(description="From `organisations`.")],
) -> str:
    """The next thing to work on: the top of your own planner, in full —
    description, checklists, dependencies, files and the comment thread.

    **This is the feed.** Somebody arranges the board — you, or an
    organisation admin doing it on your behalf — and this hands back the top
    of it: Today first, then Tomorrow, This week, Next week, Someday, and the
    manual order inside each. There is no separate queue anywhere in this
    product, which is the point: a planner entry *is* what queued means here
    and its position is the order, so the board somebody dragged into shape
    and what this returns cannot drift apart.

    **It does not step over work already `in_progress`.** A run that stopped
    halfway leaves exactly that, and reading the thread and carrying on is
    the honest next move — starting something else strands it. The status is
    on the second line and the whole thread is below it.

    **Finishing has an order, and it is not the obvious one.** Say what you
    did in a `comment` first, then `unplan_task` to take it off the board,
    and hand the work back *last*: moving `action_required_email` away from
    yourself can be the only thing that was letting you see the task at all,
    so anything you try after that may find it gone. Closing it is somebody
    else's decision either way — see `close_task`.
    """
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        row = (
            await db.execute(
                planner_service.next_stmt(
                    target_user_id=user.id, org_id=org.organisation.id, org_role=org.role
                )
            )
        ).first()
        if row is None:
            return (
                "Nothing on your planner. Somebody queues work by dropping it "
                "into one of your buckets, or you can plan something yourself "
                "with `plan_task` — `list_tasks` shows what there is."
            )
        entry, found = row
        tctx = await tasks_service.context_for(db, org, found.id, user)
        detail = await _task_detail(db, org, user, tctx)
    return f"Next on your planner ({entry.bucket}):\n\n{detail}"


@tool()
async def task_versions(ctx: Context, organisation_id: str, task_id: str) -> str:
    """Earlier versions of a task's title and description, newest first.

    Every version a save replaced, for "what did this say before somebody
    overwrote it". Read-only — restoring one is deliberately not a tool: it
    silently replaces text somebody is working on, and the person asking is
    better served by the words back in front of them than by an assistant
    picking a version for them. Copy the one they want into `update_task`
    if that is what they actually ask for.
    """
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        revisions = await tasks_service.list_revisions(db, tctx.task.id)
        if not revisions:
            return "Nothing has been saved over on this task yet."
        lines = [f"Earlier versions of {tctx.task.title}  [{tctx.task.id}]", ""]
        for revision, who in revisions:
            lines.append(
                f"{revision.created_at:%Y-%m-%d %H:%M} — replaced by "
                f"{who.email if who else 'someone since removed'}"
            )
            lines.append(f"  title: {revision.title}")
            # Stripped of markup, the same reason `task` above reads
            # `description_text` rather than the stored HTML — there is no
            # generated column here (history isn't searched), so this is
            # `richtext`'s own converter doing the same job on demand.
            body = richtext.to_plain_text(revision.description or "").strip()
            lines.append(f"  description: {body or '(none)'}")
            lines.append("")
    return "\n".join(lines)


@tool()
async def activity(
    ctx: Context,
    organisation_id: str,
    days: Annotated[int, Field(ge=1, le=90, description="How far back to look.")] = 7,
    mine_only: Annotated[
        bool, Field(description="Only tasks you own or have been asked to act on.")
    ] = False,
) -> str:
    """What changed recently — the tool for 'what did we get done last week'.

    Reports on *activity*, which includes comments, files and logged time, not
    only tasks whose status moved.
    """
    user, _ = await _caller(ctx)
    since = datetime.now(UTC) - timedelta(days=days)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        rows, _ = await tasks_service.list_page(
            db,
            org,
            user,
            limit=200,
            offset=0,
            include_closed=True,
            # Same OR as `list_tasks` above, and worded the same way — two
            # tools with one parameter name meaning two different things is
            # the kind of difference nobody discovers deliberately.
            mine_user_id=user.id if mine_only else None,
            sort="updated_at",
            descending=True,
        )
        recent = [(t, lvl) for t, lvl in rows if t.updated_at and t.updated_at >= since]
        names = await _project_names(db, org, user)
    if not recent:
        return f"Nothing has changed in the last {days} day(s)."
    closed = [t for t, _ in recent if t.closed_at and t.closed_at >= since]
    lines = [f"{len(recent)} task(s) touched in the last {days} day(s); {len(closed)} closed."]
    lines += [_one_line(t, names) for t, _ in recent]
    return "\n".join(lines)


@tool()
async def my_reminders(ctx: Context) -> str:
    """Your reminders, across every organisation. Yours alone — nobody else's
    are visible to anybody."""
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        rows = (await db.execute(reminders_service.mine_stmt(user_id=user.id))).all()
        today = reminders_service.today_for(user)
    if not rows:
        return "No reminders."
    return "\n".join(
        f"{r.remind_on}"
        f"{' (due)' if reminders_service.is_overdue(r.remind_on, today=today) else ''} "
        f"{r.note or t.title} [{t.id}]"
        for r, t in rows
    )


@tool()
async def notifications(
    ctx: Context,
    unread_only: bool = True,
    limit: Annotated[int, Field(ge=1, le=100)] = 20,
) -> str:
    """Your notification inbox, across every organisation — the same list and
    the same count the bell in the web app shows.

    Deliberately not organisation-scoped, unlike almost everything else here.
    A notification is addressed to a person, not filed in a place: some carry
    an organisation and some don't, and a count that disagreed with the bell
    would be a second, quieter answer to the same question.
    """
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        rows = await notifications_service.list_for_user(
            db, user, unread_only=unread_only, limit=limit
        )
        unread = await notifications_service.unread_count(db, user)
    # The count leads, on its own line, and is stated even when nothing is
    # listed: it is the answer to "how many", which is a different question
    # from "which ones" and the only one some callers are asking.
    header = f"{unread} unread"
    if not rows:
        return header + "." if unread == 0 else header + ", none listed."
    lines = [header + ":"]
    for row in rows:
        # `[id] | title | key=value…`, the shape every other list in this
        # module speaks — the kind used to sit unlabelled in the title's
        # place, which made this the one row here you had to know the format
        # of to read. `at` and `link` were added for the menu bar app's
        # Notifications tab: an inbox you can act on has to say how old a
        # thing is and where it goes, and a link recovered by parsing ids
        # back out of a title would be a second answer that can disagree
        # with the first.
        bits = [f"[{row.id}]", row.title, f"kind={row.kind}", f"at={row.created_at.isoformat()}"]
        if row.link_path:
            bits.append(f"link={row.link_path}")
        if row.read_at:
            bits.append("read")
        lines.append(" | ".join(bits))
    return "\n".join(lines)


def _book_line(book, level: str) -> str:
    bits = [f"[{book.id}]", book.name, f"access={level}"]
    if book.is_personal:
        bits.append("personal — only you can see it")
    if book.archived_at:
        bits.append("archived")
    return " | ".join(bits)


@tool()
async def list_books(
    ctx: Context,
    organisation_id: str,
    include_archived: bool = False,
) -> str:
    """Books in the knowledge base you can see. A book is private to its
    owner until shared, the same rule a project follows."""
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        rows = await books_service.list_visible(
            db, org, user.id, include_archived=include_archived
        )
    if not rows:
        return "No books you can see yet."
    return "\n".join(_book_line(book, level) for book, level in rows)


@tool()
async def list_articles(ctx: Context, organisation_id: str, book_id: str) -> str:
    """Articles in one book — the table of contents. Your own private drafts
    are included; anyone else's simply don't appear."""
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            bctx = await books_service.context_for(db, org, uuid.UUID(book_id), user.id)
        except Exception as exc:
            raise Denied("No such book, or you can't see it.") from exc
        rows = await articles_service.list_for_book(db, org, bctx.book.id, user.id)
    if not rows:
        return f"Nothing in {bctx.book.name} yet."
    lines = [f"{bctx.book.name}:"]
    for article, level, rev in rows:
        title = (rev.title if rev else "") or "Untitled"
        state = "private draft" if article.is_private else "published"
        lines.append(f"[{article.id}] {title} ({state}) access={level}")
    return "\n".join(lines)


@tool()
async def read_article(ctx: Context, organisation_id: str, article_id: str) -> str:
    """Everything about one article: its current text, and whether it's
    published."""
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            actx = await articles_service.context_for(db, org, uuid.UUID(article_id), user.id)
        except Exception as exc:
            raise Denied("No such article, or you can't see it.") from exc
        rev = await articles_service.latest_revision(db, actx.article.id)
        book = await db.get(Book, actx.article.book_id)
    title = (rev.title if rev else "") or "Untitled"
    state = "private draft — only you can see this" if actx.article.is_private else "published"
    lines = [
        f"{title}  [{actx.article.id}]",
        f"book={book.name if book else '?'} {state} your access={actx.level}",
    ]
    if rev and rev.body_text:
        # The stripped column, so the model reads prose rather than markup —
        # the identical reasoning `task`'s own tool has for `description_text`.
        lines.append("\n" + rev.body_text.strip())
    return "\n".join(lines)


# --- writing ------------------------------------------------------------------------


@tool()
async def create_task(
    ctx: Context,
    organisation_id: str,
    title: str,
    description: Annotated[
        str | None,
        Field(description="Markdown (headings, bold, lists, links) or plain text."),
    ] = None,
    project_id: Annotated[str | None, Field(description="Omit for a loose task.")] = None,
    owner_email: Annotated[
        str | None,
        Field(description="Who owns it. Defaults to you. Must be a member already."),
    ] = None,
    action_required_email: Annotated[
        str | None, Field(description="Who is being asked to act. They are notified.")
    ] = None,
    priority: str = "normal",
    due_on: Annotated[str | None, Field(description="YYYY-MM-DD.")] = None,
    planner_bucket: Annotated[
        str | None,
        Field(
            description="Put it straight on your own planner board. "
            f"One of: {', '.join(PLANNER_BUCKETS)}."
        ),
    ] = None,
    idempotency_key: Annotated[
        str | None,
        Field(
            description="Any string of your own. Send the SAME one if you retry "
            "this call after a timeout, and the task will not be created twice."
        ),
    ] = None,
) -> str:
    """Create a task, optionally for somebody else.

    Naming a person by email rather than id, because that is what a person
    says out loud. They must already be a member of the organisation — this
    will not invite anybody.

    `planner_bucket` is **yours**, not the owner's, even when you are
    creating this for somebody else: a planner is one person's plan for
    their own week (see models/planner.py), and putting work on a colleague's
    board because you filed a ticket for them is not a thing to do quietly.

    **If a call times out, retry it with the same `idempotency_key`.** A
    timeout says nothing about whether the task was created, and calling
    again without a key is how one request becomes two tasks.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        # Checked before anything is claimed or written. It used to be
        # validated *after* `create`, which left a stray task behind every
        # time somebody guessed a bucket name wrong — refusing and creating
        # at the same time is the worst of both.
        if planner_bucket and planner_bucket not in PLANNER_BUCKETS:
            raise Denied(
                f"{planner_bucket!r} is not a planner bucket. "
                f"One of: {', '.join(PLANNER_BUCKETS)}."
            )
        held, already = await _claim_key(db, user, idempotency_key, "create_task")
        if already is not None:
            # The first attempt landed after all. Answering with its id is
            # the whole point — the caller retried precisely because it
            # could not tell.
            return f"Already created [{already}] under that idempotency key."
        try:
            owner = await _member_by_email(db, org, owner_email)
            acting = await _member_by_email(db, org, action_required_email)
            created = await tasks_service.create(
                db,
                org,
                user,
                title=title,
                # Markdown in, always — an assistant writes **bold**, not
                # tags. A plain sentence with no markdown syntax converts to
                # itself wrapped in a single <p>, so this is never a worse
                # outcome than the old plain-text path.
                description=richtext.from_markdown(description) if description else None,
                project_id=uuid.UUID(project_id) if project_id else None,
                priority=priority,
                owner_user_id=owner,
                action_required_user_id=acting,
                due_on=date.fromisoformat(due_on) if due_on else None,
            )
        except HTTPException as exc:
            # Nothing was created, so the key must not stay claimed —
            # somebody who sent a bad argument, read the refusal and fixed it
            # would otherwise be told their own failed call was still
            # running. And the refusal has to be readable to be fixable:
            # without `_refusal`, "priority must be one of …" arrives as the
            # bare "Error executing tool create_task".
            await _release_key(db, held)
            raise _refusal(exc) from exc
        except Exception:
            await _release_key(db, held)
            raise

        if held is not None:
            # **The moment the task exists, the key is answered** — and
            # before the placement below, deliberately. Recording after it
            # would mean a failed placement released the key on a task that
            # had already committed, and the next retry would file a second
            # one: exactly the duplicate this argument exists to prevent.
            await idempotency_service.record(db, held, created.id)

        if planner_bucket:
            # Appended to the end of the bucket — `position=None`. Same
            # bargain the task screen's own bucket picker makes: fetching a
            # whole planner board to work out a midpoint, in order to place
            # one task somebody has not looked at yet, would be a strange
            # trade.
            await planner_service.place(
                db,
                target_user_id=user.id,
                target_org_role=org.role,
                org_id=org.organisation.id,
                task_id=created.id,
                bucket=planner_bucket,
            )
    return f"Created [{created.id}] {created.title}"


@tool()
async def update_task(
    ctx: Context,
    organisation_id: str,
    task_id: str,
    title: Annotated[str | None, Field(description="Omit to leave the title unchanged.")] = None,
    description: Annotated[
        str | None,
        Field(
            description="Markdown or plain text. Omit to leave it unchanged; "
            "pass an empty string to clear it."
        ),
    ] = None,
    project_id: Annotated[
        str | None,
        Field(
            description="Move it here. Pass an empty string to make it a loose task; "
            "omit to leave it where it is."
        ),
    ] = None,
    owner_email: Annotated[
        str | None,
        Field(
            description="Hand it to somebody else. Must already be a member of the organisation."
        ),
    ] = None,
    status: str | None = None,
    priority: str | None = None,
    due_on: Annotated[
        str | None, Field(description="YYYY-MM-DD. Pass an empty string to clear it.")
    ] = None,
    action_required_email: Annotated[
        str | None,
        Field(description="Who is being asked to act. Pass an empty string to clear it."),
    ] = None,
) -> str:
    """Change a task. Only the fields you pass are touched.

    **Ask before moving `status`, `owner_email` or `action_required_email`
    unless you were told to.** These three say something about the work that
    a colleague is relying on: a status is somebody's answer to "where is
    this", and the other two put a task on a named person's plate and notify
    them. Recording what you found — a comment, a checklist item ticked, a
    dependency — is yours to do freely; declaring that the work has moved on,
    or handing it to somebody, is the person's call and cheap to ask about.

    `title`, `description`, `priority`, `due_on` and `project_id` sit in
    between: fine to correct when that is plainly what was asked for, worth
    confirming when you are inferring it.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    fields: dict = {}
    if title is not None:
        fields["title"] = title
    if description is not None:
        # Markdown in, always, matching create_task — an empty string clears
        # the description rather than converting to an empty <p>.
        fields["description"] = richtext.from_markdown(description) if description else None
    if status is not None:
        fields["status"] = status
    if priority is not None:
        fields["priority"] = priority
    if due_on is not None:
        fields["due_on"] = date.fromisoformat(due_on) if due_on else None
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        if action_required_email is not None:
            fields["action_required_user_id"] = await _member_by_email(
                db, org, action_required_email
            )
        if project_id is not None:
            fields["project_id"] = uuid.UUID(project_id) if project_id else None
        # Never sent as an explicit None: a task always has an owner, and
        # unlike the other fields here there is no "clear" reading of one.
        if owner_email:
            fields["owner_user_id"] = await _member_by_email(db, org, owner_email)
        if not fields:
            return "Nothing to change."
        updated = await tasks_service.update(db, tctx, org, user, fields=fields)
    return f"Updated [{updated.id}] {updated.title}"


@tool()
async def close_task(ctx: Context, organisation_id: str, task_id: str) -> str:
    """Close a task. Only the owner — or an organisation admin — may; status
    and open/closed are separate fields, so a task can be closed from any
    status. Everyone else sees the identical refusal the web app's own
    missing button implies.

    **Don't close anything you were not asked to close.** Closing is the one
    action here that ends a piece of work rather than describing it, it is
    the owner's judgement rather than an observation, and "it looks finished
    to me" is exactly the inference to put to a person instead. If you
    believe something is done, say so in a comment and let them press it.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        task = await tasks_service.set_open(db, tctx, org, user, closed=True)
    return f"Closed [{task.id}] {task.title}"


@tool()
async def reopen_task(ctx: Context, organisation_id: str, task_id: str) -> str:
    """Reopen a closed task. Same owner-or-admin rule as closing, and the
    same restraint: somebody decided this was finished, so reopening it is
    a thing to be asked to do rather than to conclude."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        task = await tasks_service.set_open(db, tctx, org, user, closed=False)
    return f"Reopened [{task.id}] {task.title}"


@tool()
async def plan_task(
    ctx: Context,
    organisation_id: str,
    task_id: str,
    bucket: Annotated[str, Field(description=f"One of: {', '.join(PLANNER_BUCKETS)}.")],
) -> str:
    """Put a task on your own planner board, or move it between buckets.
    Appended to the end of the bucket it lands in.

    **Your board, never a colleague's** — the same rule as `planner_bucket`
    on `create_task`. A planner is one person's plan for their own week, and
    putting work onto somebody else's is done deliberately, from the web app,
    by an organisation admin who meant to.

    Planning something changes nothing about the task and notifies nobody: it
    is you saying when you intend to get to it, which is why it asks no
    permission from the owner beyond being able to see the task at all.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    # Checked before the org is even resolved, for the same reason
    # `create_task` checks it before writing anything: a guessed bucket name
    # should cost a refusal and nothing else.
    if bucket not in PLANNER_BUCKETS:
        raise Denied(f"{bucket!r} is not a planner bucket. One of: {', '.join(PLANNER_BUCKETS)}.")
    tid = _as_task_id(task_id)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        entry, planned = await planner_service.place(
            db,
            target_user_id=user.id,
            target_org_role=org.role,
            org_id=org.organisation.id,
            task_id=tid,
            bucket=bucket,
        )
    return f"Planned [{planned.id}] {planned.title} — {entry.bucket}"


@tool()
async def unplan_task(ctx: Context, organisation_id: str, task_id: str) -> str:
    """Take a task off your own planner, back to the pool. The task itself is
    untouched — this is how finished work leaves the feed without anybody
    pretending it is closed, which is a separate decision and the owner's.

    Idempotent: unplanning something that was never planned is a quiet
    success rather than an error. And it deliberately needs no access to the
    task — handing work back can take away the one route you had into it, and
    being unable to clear your own board afterwards would leave the queue
    stuck on a task you can no longer read.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    tid = _as_task_id(task_id)
    async with SessionLocal() as db:
        # Membership, not task access: this only ever deletes the caller's own
        # row, but a stranger should still be told "no such organisation"
        # rather than handed a cheerful success. It is also where the org id
        # the realtime announce carries comes from — resolved, never trusted
        # from the argument.
        org = await _org(db, user, organisation_id)
        await planner_service.remove(
            db, target_user_id=user.id, org_id=org.organisation.id, task_id=tid
        )
    return "Off your planner."


@tool()
async def comment(
    ctx: Context,
    organisation_id: str,
    task_id: str,
    body: str,
    idempotency_key: Annotated[
        str | None,
        Field(
            description="Any string of your own. Send the SAME one if you retry "
            "this call after a timeout, and the comment will not be posted twice."
        ),
    ] = None,
) -> str:
    """Add a comment to a task, as you. Everyone who can see the task sees it.

    **Posted under your own name, and marked as having come through this
    credential** — the thread shows "via {the token's name}" beside it. So
    there is no need to prefix what you write with your own name to make the
    source clear; the product records that itself, and a prefix typed into
    the body would be a convention only you remember to keep.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        held, already = await _claim_key(db, user, idempotency_key, "comment")
        if already is not None:
            return "Already posted under that idempotency key."
        try:
            thread = await conversations_service.for_task(
                db, org, user, uuid.UUID(task_id), create=True
            )
            posted = await conversations_service.post(
                db, org, thread, user, body=body, via=tok.via
            )
        except HTTPException as exc:
            # Nothing was posted, so the key goes back — see `create_task`.
            await _release_key(db, held)
            # Services here say real things — "that comment is too long",
            # "you can't comment on this" — and flattening all of them into
            # the sentence below told somebody with a 10,001-character
            # comment that their task did not exist.
            raise _refusal(exc) from exc
        except Exception as exc:
            await _release_key(db, held)
            raise Denied("No such task, or you can't comment on it.") from exc
        if held is not None:
            await idempotency_service.record(db, held, posted.id)
    return "Posted." if not tok.via else f"Posted, attributed to you via {tok.via}."


@tool()
async def tag_task(
    ctx: Context,
    organisation_id: str,
    task_id: str,
    tag: Annotated[str, Field(description="e.g. billing. Created if it's the first use.")],
) -> str:
    """Apply a tag to a task, as you. Get-or-create by name, the same as the
    web app's picker — typing a tag that already exists reuses it rather
    than making a twin. Needs write on the task, like any other edit."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        tctx.require(tasks_service.can_edit(tctx.level), "you have read-only access to this task")
        applied = await tags_service.get_or_create(db, org, user, name=tag)
        await tags_service.apply(db, tctx.task, applied)
        await tasks_service.announce(db, tctx.task, "tagged")
        current = (await tags_service.for_tasks(db, [tctx.task.id])).get(tctx.task.id, [])
    return f"Tagged [{tctx.task.id}] {tctx.task.title}: " + ", ".join(t.name for t in current)


@tool()
async def untag_task(ctx: Context, organisation_id: str, task_id: str, tag: str) -> str:
    """Take a tag off a task, by name. The tag itself survives — it's shared
    vocabulary — only this one tasking of it goes. Needs write on the task."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        tctx.require(tasks_service.can_edit(tctx.level), "you have read-only access to this task")
        existing = await tags_service.find_by_name(db, org, tag)
        if existing is None:
            raise Denied(f"No tag named {tag!r} in this organisation.")
        await tags_service.unapply(db, tctx.task, existing.id)
        await tasks_service.announce(db, tctx.task, "untagged")
    return f"Untagged [{tctx.task.id}] {tctx.task.title}: removed {existing.name!r}"


@tool()
async def add_dependency(
    ctx: Context,
    organisation_id: str,
    task_id: str,
    depends_on_task_id: Annotated[
        str,
        Field(description="What it is waiting on. You have to be able to open that one too."),
    ],
) -> str:
    """Record that one task is waiting on another. Reads left to right:
    `task_id` depends on `depends_on_task_id`.

    Use this instead of typing an id into a comment. It is what makes "what
    is blocked, and on whom?" answerable by reading a task rather than by
    reading its prose — `task` reports both directions, so the other task
    learns it is blocking this one with nothing further to record.

    **Informational, and there is deliberately no enforcement to find.**
    Closing a task with open dependencies still works; the point is
    visibility, not a gate. The graph does stay acyclic — an edge that would
    close a loop is refused rather than quietly accepted. Needs write on the
    task being edited.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        try:
            other = uuid.UUID(depends_on_task_id)
        except ValueError as exc:
            raise Denied("That is not a task id.") from exc
        # Resolves the other task through `tasks_service.context_for` itself —
        # rule 1 of `services/dependencies.py`, and the reason there is no
        # second access check written here.
        await dependencies_service.add_dependency(db, tctx, org, user, depends_on_task_id=other)
    return f"[{tctx.task.id}] {tctx.task.title} is now waiting on [{other}]."


@tool()
async def remove_dependency(
    ctx: Context, organisation_id: str, task_id: str, depends_on_task_id: str
) -> str:
    """Stop recording that `task_id` is waiting on `depends_on_task_id`.

    Named by the two tasks rather than by the link's own id, because those
    are the two ids you already have. Needs write on the task being edited.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        try:
            other = uuid.UUID(depends_on_task_id)
        except ValueError as exc:
            raise Denied("That is not a task id.") from exc
        depends_on, _ = await dependencies_service.list_dependencies(db, org, user, tctx.task.id)
        edge = next((e for e in depends_on if e.other_task_id == other), None)
        if edge is None:
            raise Denied("This task is not waiting on that one.")
        await dependencies_service.remove_dependency(db, tctx, user, edge.dependency_id)
    return f"[{tctx.task.id}] {tctx.task.title} is no longer waiting on [{other}]."


@tool()
async def add_checklist(
    ctx: Context,
    organisation_id: str,
    task_id: str,
    title: Annotated[str, Field(description="e.g. 'Before we deploy'.")],
    items: Annotated[
        list[str] | None,
        Field(description="Optional first items, in order. More later with add_checklist_item."),
    ] = None,
) -> str:
    """Put a checklist on a task, with its items if you have them.

    **Prefer this to writing the steps into a description.** An item has its
    own state, so what is outstanding is something you can read back and
    report precisely, and a person can tick one off from their phone without
    editing prose. A list of steps in a description is none of those things.

    A task can carry more than one — "packing list" and "before we ship" are
    two lists, not two sections of one. Shared task content, not a personal
    record: everyone who can see the task sees the same boxes, and anyone
    with write can tick them. Needs write on the task.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        tctx.require(tasks_service.can_edit(tctx.level), "you have read-only access to this task")
        checklist = await checklists_service.add_checklist(db, tctx.task, title=title)
        added = [
            # A blank line in a pasted list is not an item, and the service
            # would 422 on it — losing every item after it as well as the
            # blank one.
            await checklists_service.add_item(db, checklist, text=text)
            for text in (items or [])
            if text.strip()
        ]
        await tasks_service.announce(db, tctx.task, "checklist_added")
    lines = [f"Added checklist {checklist.title!r} [{checklist.id}] to {tctx.task.title}."]
    lines += [f"  [ ] {item.text}  [{item.id}]" for item in added]
    return "\n".join(lines)


@tool()
async def add_checklist_item(
    ctx: Context,
    organisation_id: str,
    task_id: str,
    checklist_id: Annotated[str, Field(description="From `task` or from `add_checklist`.")],
    text: str,
) -> str:
    """Add one item to a checklist that already exists. Needs write on the task."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        tctx.require(tasks_service.can_edit(tctx.level), "you have read-only access to this task")
        try:
            wanted = uuid.UUID(checklist_id)
        except ValueError as exc:
            raise Denied("That is not a checklist id.") from exc
        # Scoped to this task, so a checklist id belonging to another one is a
        # 404 rather than a cross-task write.
        checklist = await checklists_service.get_checklist_or_404(db, tctx.task.id, wanted)
        item = await checklists_service.add_item(db, checklist, text=text)
        await tasks_service.announce(db, tctx.task, "checklist_item_added")
    return f"Added to {checklist.title!r}: [ ] {item.text}  [{item.id}]"


@tool()
async def check_item(
    ctx: Context,
    organisation_id: str,
    task_id: str,
    item_id: Annotated[str, Field(description="From `task`'s checklist section.")],
    done: Annotated[bool, Field(description="False unticks it again.")] = True,
) -> str:
    """Tick a checklist item off, or untick it.

    Found by id across every checklist on the task, so the id `task` printed
    beside the item is the only one you need. Needs write on the task:
    ticking a box changes content everybody shares, unlike logging your own
    time against a task you can only read.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        try:
            wanted = uuid.UUID(item_id)
        except ValueError as exc:
            raise Denied("That is not a checklist item id.") from exc
        tctx.require(tasks_service.can_edit(tctx.level), "you have read-only access to this task")
        # `for_task` eager-loads items, so this walk touches no lazy
        # relationship — see `checklists.get_checklist_or_404`'s own docstring
        # for what happens when one does.
        checklists = await checklists_service.for_task(db, tctx.task.id)
        found = next(((c, i) for c in checklists for i in c.items if i.id == wanted), None)
        if found is None:
            raise Denied("No checklist item with that id on this task.")
        checklist, item = found
        item = await checklists_service.update_item(db, item, fields={"done": done})
        await tasks_service.announce(db, tctx.task, "checklist_item_toggled")
        outstanding = sum(1 for i in checklist.items if i.done_at is None)
    return (
        f"{'Ticked' if done else 'Unticked'} {item.text!r} in {checklist.title!r}. "
        f"{outstanding} left on that list."
    )


_TICK = {"x", "yes", "true", "done", "1", "✓"}
_UNTICK = {"", "no", "false", "0"}


def _pick(things, wanted: str, what: str, sheet_title: str, label=lambda t: t.label):
    """By id first, then by name ignoring case — `Server2` is what a person
    says, and the id is what `task` printed beside it. A name matching two
    things is refused rather than guessed between."""
    wanted = wanted.strip()
    by_id = [t for t in things if str(t.id) == wanted]
    if by_id:
        return by_id[0]
    by_name = [t for t in things if label(t).casefold() == wanted.casefold()]
    if len(by_name) == 1:
        return by_name[0]
    if by_name:
        raise Denied(f"More than one {what} is called {wanted!r} in {sheet_title!r}; use its id.")
    names = ", ".join(repr(label(t)) for t in things) or "none"
    raise Denied(f"No {what} {wanted!r} in {sheet_title!r}. It has: {names}.")


@tool()
async def set_sheet_cell(
    ctx: Context,
    organisation_id: str,
    task_id: str,
    sheet: Annotated[str, Field(description="The sheet's id or title, from `task`.")],
    row: Annotated[str, Field(description="The row's id or label, e.g. 'Server2'.")],
    column: Annotated[str, Field(description="The column's id or label, e.g. 'Version'.")],
    value: Annotated[
        str,
        Field(
            description=(
                "A text column: the text, or empty to clear it. "
                "A checkbox column: 'x' to tick, empty to untick."
            )
        ),
    ],
) -> str:
    """Fill in one cell of a sheet on a task — a version after a deploy, a
    tick once a server is patched.

    A sheet is a grid on a task: rows down one side (usually the things
    being tracked, such as servers), columns across the top, and each column
    holds either text or checkboxes. `task` shows every sheet with its
    current values. Rows and columns are named by a person, not by this
    tool: if the row you need isn't there, say so in a comment rather than
    putting the value somewhere else. Needs write on the task.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        tctx.require(tasks_service.can_edit(tctx.level), "you have read-only access to this task")
        # `for_task` eager-loads rows and columns, so the lookups below walk
        # loaded lists — see `sheets.get_sheet_or_404` for why that matters.
        sheets = await sheets_service.for_task(db, tctx.task.id)
        if not sheets:
            raise Denied(f"{tctx.task.title!r} has no sheets.")
        found = _pick(sheets, sheet, "sheet", tctx.task.title, label=lambda s: s.title)
        the_row = _pick(found.rows, row, "row", found.title)
        the_column = _pick(found.columns, column, "column", found.title)
        where = f"{the_row.label} · {the_column.label} in {found.title!r}"

        if the_column.kind == "text":
            cell = await sheets_service.set_value(db, the_row, the_column, user, value)
            await tasks_service.announce(db, tctx.task, "sheet_cell_set")
            return f"Set {where} to {cell[0].value!r}." if cell else f"Cleared {where}."

        wanted = value.strip().casefold()
        if wanted in _TICK:
            await sheets_service.check_cell(db, the_row, the_column, user)
            await tasks_service.announce(db, tctx.task, "sheet_cell_checked")
            return f"Ticked {where}."
        if wanted in _UNTICK:
            await sheets_service.uncheck_cell(db, the_row, the_column)
            await tasks_service.announce(db, tctx.task, "sheet_cell_unchecked")
            return f"Unticked {where}."
        raise Denied(
            f"{the_column.label!r} holds checkboxes: send 'x' to tick it or an empty "
            "value to untick it."
        )


@tool()
async def attach_file(
    ctx: Context,
    organisation_id: str,
    task_id: str,
    filename: Annotated[str, Field(description="e.g. screenshot.png")],
    content_type: Annotated[
        str, Field(description="MIME type, e.g. image/png. Codec parameters are stripped.")
    ],
    content_base64: Annotated[str, Field(description="The file's bytes, base64-encoded.")],
) -> str:
    """Attach a file to a task's Files panel, as you.

    The bytes travel in this call, unlike the browser: a browser uploads
    straight to storage and the API never sees the bytes, because a phone
    video shouldn't occupy a worker for two minutes. An assistant has no
    browser and no direct route to the bucket, so this is the one place in
    the product where a file passes through the API — deliberately, and only
    here. Keep it to things you'd actually paste into a chat (a screenshot, a
    short recording, a PDF); base64 costs about a third more than the file's
    own size, both over the wire and in this conversation's context.

    Same rules as everywhere else a file lands: the type has to be one this
    product accepts, there's a size ceiling, and you need write access on the
    task — attaching changes what the task *is*, which is a stricter bar than
    commenting on it.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    try:
        raw = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise Denied("That doesn't look like valid base64.") from exc
    if not raw:
        raise Denied("That file is empty.")
    if len(raw) > settings.attachment_max_bytes:
        limit = settings.attachment_max_bytes // (1024 * 1024)
        raise Denied(f"That file is larger than {limit}MB.")

    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
        tctx.require(tasks_service.can_edit(tctx.level), "you have read-only access to this task")

        attachment, _upload_url = await attachments_service.create(
            db, user, filename=filename, content_type=content_type, task=tctx.task
        )
        # Steps 2 and 3 of the usual handshake, done server-side: write the
        # bytes ourselves rather than handing back a presigned URL nobody here
        # can PUT to, then run the same confirm the browser path runs — the
        # real size and the real content-type win over whatever was declared.
        await s3.put_object_bytes(attachment.storage_key, raw, attachment.content_type)
        ready = await attachments_service.confirm(db, attachment, user)
        await tasks_service.announce(db, tctx.task, "file_added")
    return (
        f"Attached [{ready.id}] {ready.filename} ({ready.size_bytes} bytes) "
        f"to [{tctx.task.id}] {tctx.task.title}"
    )


@tool()
async def create_book(
    ctx: Context,
    organisation_id: str,
    name: str,
    description: Annotated[str | None, Field(description="Optional.")] = None,
) -> str:
    """Create a book. You own it, and to begin with nobody else can see it —
    not even the rest of the organisation. Sharing it is a web-only action,
    from its Access panel."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        bctx = await books_service.create(
            db, org, name=name, description=description, user=user
        )
    return f"Created [{bctx.book.id}] {bctx.book.name}"


@tool()
async def create_article(
    ctx: Context,
    organisation_id: str,
    book_id: str,
    title: str = "",
) -> str:
    """Start a new article in a book. Born as your own private draft —
    nobody else, not even an organisation admin, sees it until you publish
    it with `publish_article`. Needs write access on the book."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            bctx = await books_service.context_for(db, org, uuid.UUID(book_id), user.id)
        except Exception as exc:
            raise Denied("No such book, or you can't see it.") from exc
        article, revision = await articles_service.create(db, bctx, user, title=title)
    return (
        f"Created [{article.id}] {revision.title or 'Untitled'} "
        f"in {bctx.book.name} — private draft"
    )


@tool()
async def edit_article(
    ctx: Context,
    organisation_id: str,
    article_id: str,
    title: Annotated[
        str | None, Field(description="Omit to leave the title unchanged.")
    ] = None,
    body: Annotated[
        str | None,
        Field(
            description="Markdown (headings, bold, lists, links) or plain text. "
            "Omit to leave the body unchanged."
        ),
    ] = None,
) -> str:
    """Edit an article's title and/or body, as an editing session — the
    identical mechanics the web editor uses. Reopening within half an hour of
    your own last edit continues that same session; longer than that, or
    somebody else's edit in between, starts a fresh revision and freezes the
    old one into history. Needs write access on the article.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    if title is None and body is None:
        return "Nothing to change."
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            actx = await articles_service.context_for(db, org, uuid.UUID(article_id), user.id)
        except Exception as exc:
            raise Denied("No such article, or you can't see it.") from exc
        revision = await articles_service.start_editing_session(db, actx, user)
        saved = await articles_service.autosave_revision(
            db,
            actx,
            revision,
            title=title if title is not None else revision.title,
            # Converted only when it's the fresh value from this call —
            # `revision.body` (the fallback when `body` is omitted) is
            # already-stored HTML from a previous session and must not be
            # run through the markdown parser a second time.
            body=richtext.from_markdown(body) if body is not None else revision.body,
        )
    return f"Saved [{actx.article.id}] {saved.title or 'Untitled'}"


@tool()
async def publish_article(ctx: Context, organisation_id: str, article_id: str) -> str:
    """Publish an article — the only thing that makes it visible to anyone
    the book is shared with. Owner-only, the same `can_hide`-shaped rule a
    task's own hide/unhide follows."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            actx = await articles_service.context_for(db, org, uuid.UUID(article_id), user.id)
        except Exception as exc:
            raise Denied("No such article, or you can't see it.") from exc
        await articles_service.set_private(db, actx, user, is_private=False)
    return f"Published [{actx.article.id}]"


@tool()
async def unpublish_article(ctx: Context, organisation_id: str, article_id: str) -> str:
    """Make a published article a private draft again — back to only you.
    Owner-only."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            actx = await articles_service.context_for(db, org, uuid.UUID(article_id), user.id)
        except Exception as exc:
            raise Denied("No such article, or you can't see it.") from exc
        await articles_service.set_private(db, actx, user, is_private=True)
    return f"Made [{actx.article.id}] private again"


@tool()
async def attach_article_file(
    ctx: Context,
    organisation_id: str,
    article_id: str,
    filename: Annotated[str, Field(description="e.g. diagram.png")],
    content_type: Annotated[
        str, Field(description="MIME type, e.g. image/png. Codec parameters are stripped.")
    ],
    content_base64: Annotated[str, Field(description="The file's bytes, base64-encoded.")],
) -> str:
    """Attach a file to an article, as you — the same deliberate exception
    `attach_file` documents for tasks: the bytes travel in this call because
    an assistant has no browser and no direct route to storage. Keep it to
    things you'd actually paste into a chat; base64 costs about a third more
    than the file's own size, both over the wire and in this conversation's
    context.

    Lands on the article's current editing session, opened or continued the
    same way `edit_article` does — an old revision in history keeps whatever
    was attached to it at the time. Needs write access on the article.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    try:
        raw = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise Denied("That doesn't look like valid base64.") from exc
    if not raw:
        raise Denied("That file is empty.")
    if len(raw) > settings.attachment_max_bytes:
        limit = settings.attachment_max_bytes // (1024 * 1024)
        raise Denied(f"That file is larger than {limit}MB.")

    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            actx = await articles_service.context_for(db, org, uuid.UUID(article_id), user.id)
        except Exception as exc:
            raise Denied("No such article, or you can't see it.") from exc
        revision = await articles_service.start_editing_session(db, actx, user)

        attachment, _upload_url = await attachments_service.create(
            db, user, filename=filename, content_type=content_type, article_revision=revision
        )
        # Steps 2 and 3 of the usual handshake, done server-side — see
        # `attach_file`'s own docstring for why this is the one place a
        # file's bytes pass through the API at all.
        await s3.put_object_bytes(attachment.storage_key, raw, attachment.content_type)
        ready = await attachments_service.confirm(db, attachment, user)
    return (
        f"Attached [{ready.id}] {ready.filename} ({ready.size_bytes} bytes) "
        f"to [{actx.article.id}]"
    )


# --- facts and recall ----------------------------------------------------------------
#
# The agent-memory half of the knowledge base: `recall` at the start of a piece
# of work, `remember` when something turns up that the next session should
# know. Both over the ordinary services — `recall_service` resolves every kind
# through its own access expression, so a token sees exactly what its person
# can open, and nothing it summarises came from anywhere else.


def _as_uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise Denied(f"No such {what}, or you can't see it.") from exc


def _recalled_line(item) -> str:
    """Two lines per hit: what and where, then the passage that matched. The
    id leads, as everywhere in this module, so a follow-up call can use it."""
    bits = [f"[{item.id}]", item.kind, item.title]
    if item.context:
        bits.append(f"in {item.context}")
    bits.append(item.when.date().isoformat())
    if item.tags:
        bits.append("tags=" + ",".join(item.tags))
    if item.kind == "fact" and (item.by or item.via):
        bits.append("by " + (item.by or "?") + (f" via {item.via}" if item.via else ""))
    if item.inactive:
        bits.append({"fact": "SUPERSEDED", "task": "closed"}.get(item.kind, "archived"))
    bits.append(f"matched={item.matched}")
    line = " | ".join(bits)
    if item.snippet and item.snippet != item.title:
        line += "\n    " + item.snippet[:400]
    return line


@tool()
async def recall(
    ctx: Context,
    organisation_id: str,
    query: Annotated[
        str,
        Field(
            description="A question or a description of the situation, in plain words — "
            "it is matched by meaning as well as by text, so a paraphrase finds it."
        ),
    ],
    tags: Annotated[
        list[str] | None,
        Field(description="Only things carrying ALL of these tags, e.g. ['app:leadflow']."),
    ] = None,
    kinds: Annotated[
        list[str] | None,
        Field(description="Any of 'fact', 'article', 'task'. Default: all three."),
    ] = None,
    include_superseded: Annotated[
        bool, Field(description="Also return facts that were superseded.")
    ] = False,
    limit: Annotated[int, Field(gt=0, le=50)] = 10,
) -> str:
    """What does the team already know about this? Searches facts, articles
    and tasks — closed ones included — by meaning and by text, best first.

    **Call this at the start of any task that touches a named system, server,
    integration or past incident**, before proposing a design or a fix. Treat
    what comes back as a hint, not a fact: a memory can be stale. Check it
    against the code or the live system before acting on it, and if it turns
    out to be wrong, say so — supersede it with `supersede_fact`.
    """
    user, _ = await _caller(ctx)
    wanted = tuple(kinds or recall_service.KINDS)
    if any(k not in recall_service.KINDS for k in wanted):
        raise Denied("kinds must be any of: fact, article, task.")
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        result = await recall_service.recall(
            db,
            org,
            user.id,
            q=query,
            kinds=wanted,
            tags=tags or [],
            include_inactive=include_superseded,
            limit=limit,
        )
    if result.unknown_tags:
        return (
            "No tag called " + ", ".join(repr(t) for t in result.unknown_tags) + " exists, "
            "so nothing carries it. Drop it, or check the spelling."
        )
    note = "" if result.semantic else " (text search only — semantic search is unavailable)"
    if not result.items:
        return f"Nothing recalled for {query!r}{note}."
    header = f"{len(result.items)} recalled{note}:"
    return header + "\n" + "\n".join(_recalled_line(i) for i in result.items)


@tool()
async def list_facts(
    ctx: Context,
    organisation_id: str,
    book_id: str,
    include_superseded: bool = False,
    limit: Annotated[int, Field(gt=0, le=200)] = 30,
) -> str:
    """The facts in one book, newest first. `recall` is usually the better
    question; this is for reading a book's facts through."""
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            bctx = await books_service.context_for(
                db, org, _as_uuid(book_id, "book"), user.id
            )
        except HTTPException as exc:
            raise Denied("No such book, or you can't see it.") from exc
        rows, total = await facts_service.list_for_book(
            db, org, bctx.book.id, user.id, include_superseded=include_superseded, limit=limit
        )
        tags = await tags_service.for_facts(db, [f.id for f, _ in rows])
    if not rows:
        return f"No facts in {bctx.book.name} yet."
    lines = [f"{bctx.book.name}:"]
    for fact, _level in rows:
        bits = [f"[{fact.id}]", fact.created_at.date().isoformat()]
        if tags.get(fact.id):
            bits.append("tags=" + ",".join(t.name for t in tags[fact.id]))
        if fact.superseded_at:
            bits.append("SUPERSEDED")
        lines.append(" | ".join(bits) + "\n    " + " ".join(fact.body.split()))
    if total > len(rows):
        lines.append(f"({len(rows)} of {total} — ask for a larger limit.)")
    return "\n".join(lines)


_FACT_BODY = Annotated[
    str,
    Field(
        description="A few self-contained sentences, plain text. Name the system, "
        "server and date explicitly; don't rely on context ('this', 'the box')."
    ),
]
_FACT_TAGS = Annotated[
    list[str] | None,
    Field(description="Labels to filter recall by, e.g. ['app:leadflow', 'type:gotcha']."),
]


def _check_fact_body(body: str) -> None:
    # Pre-validated for `record_change`'s reason: the service's 422 is fine
    # through `_refusing`, but this one says what to do instead.
    if not body.strip():
        raise Denied("A fact needs something in it.")
    if len(body.strip()) > MAX_FACT_LENGTH:
        raise Denied(
            f"That is too long for a fact (limit {MAX_FACT_LENGTH} characters). "
            "Something with steps belongs in an article — see `create_article`."
        )


async def _kick_embeddings() -> None:
    try:
        await sweep_embeddings.kiq()
    except Exception:  # noqa: BLE001 — the scheduled sweep gets there regardless
        pass


@tool()
async def remember(
    ctx: Context,
    organisation_id: str,
    body: _FACT_BODY,
    tags: _FACT_TAGS = None,
    book_id: Annotated[
        str | None,
        Field(
            description="Leave this out. Your personal memory book is found (or made) "
            "for you; naming it is allowed, naming any other book is refused — "
            "use `share_fact` for that."
        ),
    ] = None,
) -> str:
    """Write something down in **your own memory** — a personal book only
    you can see; nobody else, organisation admins included. This is the
    default place for anything worth knowing next session: a preference, a
    gotcha that cost time, a decision and its reason, what an incident turned
    out to be. Your memory is searched by `recall` alongside what the team
    has shared.

    If it is technical and your colleagues would want it too, offer to
    `share_fact` it into a shared book instead (or as well) — that one is
    seen by other people, so it is theirs to agree to.

    Don't write a transcript, speculation as fact, or anything secret —
    credentials, keys, tokens, personal data. One fact per call; something
    with steps belongs in an article. Before writing, `recall` to check it
    isn't already known — and if what you found is now wrong, supersede the
    old fact rather than writing a contradicting one beside it.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    _check_fact_body(body)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        if book_id is None:
            bctx = await books_service.personal_book(db, org, user)
        else:
            try:
                bctx = await books_service.context_for(
                    db, org, _as_uuid(book_id, "book"), user.id
                )
            except HTTPException as exc:
                raise Denied("No such book, or you can't see it.") from exc
            if not bctx.book.is_personal:
                raise Denied(
                    f"{bctx.book.name} is a shared book. `remember` writes only to your "
                    "personal memory — leave book_id out. To file it where colleagues "
                    "will read it, use `share_fact`."
                )
        fact = await facts_service.create(
            db, org, bctx, user, body=body, tags=tags or [], via=tok.via
        )
    await _kick_embeddings()
    return f"Remembered [{fact.id}] in {bctx.book.name} (personal — only you can see it)."


@tool()
async def share_fact(
    ctx: Context,
    organisation_id: str,
    book_id: Annotated[
        str, Field(description="The shared book to file it in — see `list_books`.")
    ],
    body: _FACT_BODY,
    tags: _FACT_TAGS = None,
) -> str:
    """File a fact in a **shared** book, where everyone the book is shared
    with reads it at once — there is no draft step. For technical knowledge
    your colleagues should have: a gotcha, a decision and its reason, a
    runbook-level fact, what an incident turned out to be.

    **Other people will read this, so ask first** unless you were told to
    share it: say what you would file and where. Anything personal, or only
    useful to you, belongs in `remember` instead. The same rules as
    `remember` otherwise: self-contained, no secrets or personal data, one
    fact per call, `recall` first and supersede rather than contradict.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    _check_fact_body(body)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            bctx = await books_service.context_for(db, org, _as_uuid(book_id, "book"), user.id)
        except HTTPException as exc:
            raise Denied("No such book, or you can't see it.") from exc
        if bctx.book.is_personal:
            raise Denied(
                "That is your personal memory book — nobody else can read it. "
                "Use `remember` for it, or name a shared book from `list_books`."
            )
        fact = await facts_service.create(
            db, org, bctx, user, body=body, tags=tags or [], via=tok.via
        )
    await _kick_embeddings()
    return f"Shared [{fact.id}] in {bctx.book.name}."


@tool()
async def supersede_fact(
    ctx: Context,
    organisation_id: str,
    fact_id: str,
    by_fact_id: Annotated[
        str | None,
        Field(description="The fact that replaces it, if one does — `remember` that first."),
    ] = None,
) -> str:
    """Mark a fact as no longer true. It leaves `recall` but stays in history,
    pointing at its replacement. Use this when you find a recalled fact is
    wrong or out of date — a correction is something you recorded, not a
    decision you took, so it doesn't need asking about."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            fctx = await facts_service.context_for(db, org, _as_uuid(fact_id, "fact"), user.id)
        except HTTPException as exc:
            raise Denied("No such fact, or you can't see it.") from exc
        by = _as_uuid(by_fact_id, "replacement fact") if by_fact_id else None
        try:
            await facts_service.supersede(db, org, fctx, user, by_fact_id=by)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise Denied("No such replacement fact, or you can't see it.") from exc
            raise
    return f"Superseded [{fact_id}]" + (f" by [{by_fact_id}]." if by_fact_id else ".")


@tool()
async def tag_article(ctx: Context, organisation_id: str, article_id: str, tag: str) -> str:
    """Put a tag on an article — the same vocabulary tasks and facts use, so
    `recall` with that tag finds it. Created if it doesn't exist yet."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            actx = await articles_service.context_for(
                db, org, _as_uuid(article_id, "article"), user.id
            )
        except HTTPException as exc:
            raise Denied("No such article, or you can't see it.") from exc
        actx.require(
            access_service.can_write(actx.level), "you have read-only access to this article"
        )
        found = await tags_service.get_or_create(db, org, user, name=tag)
        await tags_service.apply_to_article(db, actx.article, found)
    return f"Tagged {found.name}."


@tool()
async def untag_article(ctx: Context, organisation_id: str, article_id: str, tag: str) -> str:
    """Take a tag off an article, by name."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            actx = await articles_service.context_for(
                db, org, _as_uuid(article_id, "article"), user.id
            )
        except HTTPException as exc:
            raise Denied("No such article, or you can't see it.") from exc
        actx.require(
            access_service.can_write(actx.level), "you have read-only access to this article"
        )
        found = await tags_service.find_by_name(db, org, tag)
        if found is not None:
            await tags_service.unapply_from_article(db, actx.article, found.id)
    return f"Removed {tag}." if found else f"There is no tag called {tag!r}."


@tool()
async def create_reminder(
    ctx: Context,
    organisation_id: str,
    remind_on: Annotated[str, Field(description="YYYY-MM-DD.")],
    task_id: Annotated[
        str | None, Field(description="Anchor it to a task. Omit for a standalone reminder.")
    ] = None,
    title: Annotated[
        str | None,
        Field(description="Required for a standalone reminder (no task_id); ignored otherwise."),
    ] = None,
    note: Annotated[str | None, Field(description="Optional detail.")] = None,
) -> str:
    """Set a reminder for yourself — anchored to a task, or standalone.
    Yours alone; nobody else, ever, sees it."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    if not task_id and not title:
        raise Denied("A standalone reminder needs a title; a task-anchored one needs task_id.")
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        if task_id:
            try:
                tctx = await tasks_service.context_for(db, org, uuid.UUID(task_id), user)
            except Exception as exc:
                raise Denied("No such task, or you can't see it.") from exc
            row = await reminders_service.create(
                db, tctx.task, user, remind_on=date.fromisoformat(remind_on), note=note
            )
            return f"Reminder set on [{tctx.task.id}] {tctx.task.title} for {row.remind_on}"
        row = await reminders_service.create_standalone(
            db, org, user, remind_on=date.fromisoformat(remind_on), title=title, note=note
        )
    return f"Reminder set: {row.title} for {row.remind_on}"


@tool()
async def update_reminder(
    ctx: Context,
    reminder_id: str,
    remind_on: Annotated[
        str | None, Field(description="YYYY-MM-DD. Omit to leave unchanged.")
    ] = None,
    title: Annotated[
        str | None, Field(description="Only meaningful for a standalone reminder.")
    ] = None,
    note: str | None = None,
    done: Annotated[bool | None, Field(description="Mark it done, or undone.")] = None,
) -> str:
    """Move, re-word, or mark a reminder done. Yours alone."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    fields: dict = {}
    if remind_on is not None:
        fields["remind_on"] = date.fromisoformat(remind_on)
    if title is not None:
        fields["title"] = title
    if note is not None:
        fields["note"] = note
    if done is not None:
        fields["done"] = done
    if not fields:
        return "Nothing to change."
    async with SessionLocal() as db:
        try:
            row = await reminders_service.get_or_404(db, uuid.UUID(reminder_id), user)
        except Exception as exc:
            raise Denied("No such reminder.") from exc
        updated = await reminders_service.update_one(db, row, user, fields=fields)
    what = updated.title or updated.note or updated.id
    return f"Updated reminder: {what} for {updated.remind_on}"


@tool()
async def changelog(
    ctx: Context,
    organisation_id: str,
    query: Annotated[
        str | None,
        Field(description="Optional text to narrow by. Typo-tolerant, same matcher as `search`."),
    ] = None,
    limit: Annotated[int, Field(gt=0, le=200, description="How many entries.")] = 20,
) -> str:
    """The organisation's changelog: a dated record of what happened — a
    version lift, a config change, a supplier switched. Newest first, by the
    date the thing happened rather than the date somebody typed it in.

    Read by every member of the organisation; there is no per-entry
    visibility to resolve. Use `record_change` to add one.
    """
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        rows, total = await changelog_service.list_page(
            db, org, limit=limit, offset=0, q=query or ""
        )
    if not rows:
        return "Nothing in the changelog." if not query else f"Nothing matches {query!r}."
    lines = [
        # The date first, because that is what a log is read by. One line per
        # entry, description collapsed — same density as `_one_line` for a
        # task, and for the same reason.
        f"[{entry.id}] {entry.happened_on} | {' '.join(entry.description.split())[:160]}"
        + (f" | by {author.display_name or author.email}" if author else "")
        for entry, author in rows
    ]
    # Says what this is a page *of*, the same honesty the REST list keeps
    # with `X-Total-Count` — a caller that believes it has everything and
    # doesn't is the failure this avoids.
    if total > len(rows):
        lines.append(f"({len(rows)} of {total} — ask for a larger limit, or narrow with a query.)")
    return "\n".join(lines)


@tool()
async def record_change(
    ctx: Context,
    organisation_id: str,
    description: Annotated[str, Field(description="What happened. Plain text, not markdown.")],
    happened_on: Annotated[
        str | None,
        Field(description="The date it happened, YYYY-MM-DD. Defaults to your today."),
    ] = None,
) -> str:
    """Add an entry to the organisation's changelog. Any member may.

    **`happened_on` is the date the thing happened, not today by
    necessity** — Tuesday's version lift is routinely recorded on Thursday,
    and filing it under Thursday is the mistake this field exists to avoid.
    If the person says when, pass it; if they don't, leave it out and it
    takes your own today rather than the server's.

    Plain text, deliberately: unlike `create_task`'s description this is
    never rendered as HTML, so markdown syntax would show up literally.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    when: date | None = None
    if happened_on:
        try:
            when = date.fromisoformat(happened_on)
        except ValueError as exc:
            # Anticipated, so it says so — an unhandled ValueError would
            # reach the client as the bare "Error executing tool" string.
            raise Denied("The date must be YYYY-MM-DD.") from exc
    # Pre-validated here rather than left to the service, for `create_spark`'s
    # own reason: `clean_description` raises a 422, which the SDK treats as a
    # crash and withholds the text of. Anticipated, so it says so.
    if not description.strip():
        raise Denied("A changelog entry needs a description.")
    if len(description.strip()) > MAX_CHANGELOG_DESCRIPTION:
        raise Denied(
            f"That description is too long (limit {MAX_CHANGELOG_DESCRIPTION} characters). "
            "It is refused rather than cut, because half an entry says something else."
        )
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        entry = await changelog_service.create(
            db, org, user, description=description, happened_on=when
        )
    return f"Recorded [{entry.id}] {entry.happened_on}: {' '.join(entry.description.split())[:160]}"


@tool()
async def create_spark(
    ctx: Context,
    body: Annotated[str, Field(description="One field. A thought, a link, a note to self.")],
) -> str:
    """Capture a spark: a stray thought, not yet a task. Yours alone —
    nobody else, not even an organisation admin, ever sees it.

    Takes no organisation, like `my_reminders` and `notifications`: the
    point of a capture tool is catching a thought regardless of which
    organisation happens to be open when it strikes, and a spark carries no
    `organisation_id` at all.

    Use this rather than `create_task` when there is nothing to do yet.
    A task is work somebody is accountable for; a spark is a line in a
    notebook, reviewed and turned into something else — or deleted — later
    on the `/sparks` screen.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    if not body.strip():
        # The service raises a 422 for this, which the SDK would take as a
        # crash and withhold the text of. Anticipated, so it says so.
        raise Denied("A spark needs something in it.")
    async with SessionLocal() as db:
        row = await sparks_service.create(db, user, body=body)
    # One line, whatever was captured: a spark has no title to report back
    # instead, and the body is short by construction.
    return f"Saved [{row.id}] {row.body.splitlines()[0][:120]}"


@tool()
async def intake_propose(
    ctx: Context,
    text: Annotated[
        str,
        Field(
            description="The pasted list: one thing per line, details indented under it. "
            "Bullets and numbering are fine."
        ),
    ],
    organisation_id: Annotated[
        str | None,
        Field(description="Where a line goes when nothing points anywhere else. Optional."),
    ] = None,
) -> str:
    """Sort a loose list into proposed tasks across every organisation the
    person is in — the `/intake` screen's first half. **Writes nothing.**

    For each line: the organisation, project, priority and action-required
    person it probably belongs to, and whether it **already exists** as a
    task they can see. A line marked "already a task" should normally become
    a comment on that task (or just a noted mention), not a second copy —
    and one marked "LOOK AT IT" has been raised two or more times before
    through intake: say so to the person plainly.

    The person's own intake rules (set on the `/intake` screen) apply here
    too: organisations they switched off are left out, and their written
    rules go to the language model.

    Then call `intake_commit` with the rows to do. The proposal is a guess:
    show it to the person and let them correct it before committing, unless
    they asked you to just file everything.
    """
    user, _tok = await _caller(ctx)
    default_org = None
    if organisation_id:
        try:
            default_org = uuid.UUID(organisation_id)
        except ValueError as exc:
            raise Denied("organisation_id must be a UUID.") from exc
    async with SessionLocal() as db:
        result = await intake_service.propose(db, user, text=text, organisation_id=default_org)

    orgs = {o.ctx.organisation.id: o for o in result.options}
    projects = {p.id: p.name for o in result.options for p in o.projects}
    people = {uid: name for o in result.options for uid, name, _e in o.members}
    if result.ai:
        how = "Sorted by a language model, using organisation descriptions and similar tasks."
    elif result.ai_error:
        how = f"Sorted by similarity only — the language model didn't answer ({result.ai_error})."
    else:
        how = "Sorted by similarity to existing tasks only; no language model is configured."
    lines = [how, "", "Organisations (projects you can file into):"]
    for o in result.options:
        org = o.ctx.organisation
        listed = ", ".join(f"{p.name} [{p.id}]" for p in o.projects) or "none"
        lines.append(f"  {org.name} [{org.id}] — {listed}")
    lines.append("")
    for p in result.items:
        org = orgs.get(p.organisation_id)
        lines.append(f"{p.index}. {p.line.splitlines()[0]}")
        match = p.match
        if match is not None:
            where = orgs[match.organisation_id].ctx.organisation.name
            state = "closed" if match.closed else match.status
            lines.append(
                f"   already a task: [{match.task_id}] {match.title} "
                f"({where}{' · ' + match.project_name if match.project_name else ''}, {state})"
            )
            if match.times_mentioned:
                loud = " — LOOK AT IT" if intake_service.nag(match.times_mentioned) else ""
                lines.append(f"   raised {match.times_mentioned} time(s) before{loud}")
        bits = [
            f"title: {p.title}",
            f"organisation: {org.ctx.organisation.name if org else '?'} [{p.organisation_id}]",
            f"project: {projects.get(p.project_id, 'none')}"
            + (f" [{p.project_id}]" if p.project_id else ""),
            f"priority: {p.priority}",
        ]
        if p.action_required_user_id:
            bits.append(
                f"action required: {people.get(p.action_required_user_id)} "
                f"[{p.action_required_user_id}]"
            )
        lines.append("   proposed new task — " + "; ".join(bits))
        if p.description:
            lines.append(f"   description: {' '.join(p.description.split())[:200]}")
        others = [c for c in p.candidates if c.task_id != p.match_task_id]
        if others:
            lines.append(
                "   similar: " + "; ".join(f"[{c.task_id}] {c.title}" for c in others)
            )
    return "\n".join(lines)


class IntakeRow(BaseModel):
    action: str = Field(
        description="create (a new task), comment (on task_id), or mention (only note "
        "that task_id came up again — nothing anyone sees)."
    )
    organisation_id: str = Field(description="For a comment or mention: the task's organisation.")
    line: str = Field(default="", description="The original line, as pasted.")
    title: str | None = Field(default=None, description="create: the task title.")
    description: str | None = Field(default=None, description="create: markdown.")
    project_id: str | None = None
    priority: str = "normal"
    action_required_user_id: str | None = None
    task_id: str | None = Field(default=None, description="comment / mention: the existing task.")
    comment: str | None = Field(
        default=None, description="comment: the text. Defaults to a quote of the line."
    )


@tool()
async def intake_commit(ctx: Context, rows: list[IntakeRow]) -> str:
    """Do the rows of an `intake_propose` proposal — the `/intake` screen's
    Save. Each row is done on its own: one refused row (a project the
    person can only read, a task they can't see) costs nobody the rest, and
    the answer says which and why.

    Every row that points at a task — created, commented on, or a
    `mention` — counts as the person raising it once more, which is what
    makes a later `intake_propose` say "LOOK AT IT".
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    if not rows:
        raise Denied("Nothing to do: pass at least one row.")
    if len(rows) > intake_service.MAX_ITEMS:
        raise Denied(f"At most {intake_service.MAX_ITEMS} rows at a time.")

    def _uuid(value: str | None, what: str) -> uuid.UUID | None:
        if not value:
            return None
        try:
            return uuid.UUID(value)
        except ValueError as exc:
            raise Denied(f"{what} must be a UUID.") from exc

    parsed = []
    for row in rows:
        if row.action not in intake_service.ACTIONS:
            raise Denied(f"action must be one of {', '.join(intake_service.ACTIONS)}.")
        if row.priority not in PRIORITIES:
            raise Denied(f"priority must be one of {', '.join(PRIORITIES)}.")
        parsed.append(
            intake_service.Row(
                action=row.action,
                organisation_id=_uuid(row.organisation_id, "organisation_id"),
                line=row.line,
                title=row.title,
                description=row.description,
                project_id=_uuid(row.project_id, "project_id"),
                priority=row.priority,
                action_required_user_id=_uuid(
                    row.action_required_user_id, "action_required_user_id"
                ),
                task_id=_uuid(row.task_id, "task_id"),
                comment=row.comment,
            )
        )
    async with SessionLocal() as db:
        outcomes = await intake_service.commit(db, user, parsed, via=tok.via)
    verb = {"create": "Created", "comment": "Commented on", "mention": "Noted"}
    lines = []
    for o in outcomes:
        if o.ok:
            lines.append(f"{o.index}. {verb[o.action]} [{o.task_id}] {o.title}")
        else:
            lines.append(f"{o.index}. Not done: {o.error}")
    done = sum(o.ok for o in outcomes)
    lines.append(f"{done} of {len(outcomes)} done.")
    return "\n".join(lines)


@tool()
async def start_timer(ctx: Context, organisation_id: str, task_id: str) -> str:
    """Start timing this task, as you. Starting stops whatever timer you
    already had running elsewhere — switching tasks is the normal case, not
    an error. `read` on the task is enough: time is a record of what you
    did."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            entry, stopped = await time_tracking.start(db, org, user, uuid.UUID(task_id))
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
    line = f"Timer started on [{entry.task_id}]"
    if stopped:
        line += f" (stopped the one running on [{stopped.task_id}])"
    return line


@tool()
async def running_timer(ctx: Context) -> str:
    """What you are timing right now, in any organisation, or nothing.

    Takes no organisation, like `notifications` and `my_reminders`, and for
    the same reason those don't: there is **one running timer per person
    across the whole installation** — a database constraint, not a
    convention — so "which organisation" is an answer this gives rather than
    a question it asks. A timer started yesterday in one organisation has to
    be findable today from another, or you discover it on Monday.

    `read` is enough. Knowing what your own clock is on is not a write.
    """
    user, _ = await _caller(ctx)
    async with SessionLocal() as db:
        running = await time_tracking.running_with_task(db, user)
    if running is None:
        return "Nothing is running."
    entry, task = running
    elapsed = time_tracking.duration_seconds(entry.started_at, None, now=datetime.now(UTC))
    # The task's id first, in brackets, like every other row here — and the
    # organisation named as `organisation_id=` rather than `org=` so the
    # value can be handed straight back to any of the tools that ask for one,
    # which is the next thing a caller does with it (`stop_timer` needs none,
    # but `task` and `update_task` both do).
    bits = [
        f"[{task.id}]",
        task.title,
        f"organisation_id={task.organisation_id}",
        f"elapsed={time_tracking.format_duration(elapsed)}",
        f"started={entry.started_at.isoformat()}",
    ]
    # Only while "still working on this?" is waiting — when it runs out and
    # the timer pauses itself. A client shows the question and answers it
    # with `answer_check_in`. See services/check_ins.py.
    if entry.check_in_deadline is not None:
        bits.append(f"check_in_deadline={entry.check_in_deadline.isoformat()}")
    return " | ".join(bits)


@tool()
async def answer_check_in(
    ctx: Context,
    still_working: Annotated[
        bool, Field(description="True to carry on timing, false to stop the timer now.")
    ],
) -> str:
    """Answer "still working on this?" for your running timer.

    While a timer runs, the server asks now and then whether you are still
    on it — `running_timer` shows `check_in_deadline=` while it waits — and
    nobody answering by then pauses the timer. Answer only what the person
    said: this is their timesheet, not a guess about it."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        outcome = await check_ins_service.answer(db, user, still_working=still_working)
    return {
        check_ins_service.CONFIRMED: "Carrying on.",
        check_ins_service.STOPPED: "Stopped the timer.",
        check_ins_service.GONE: "Nothing is running.",
    }[outcome]


@tool()
async def stop_timer(ctx: Context) -> str:
    """Stop whatever timer is currently running, in any organisation.
    Idempotent — nothing running is not an error."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        entry = await time_tracking.stop(db, user)
    return f"Stopped timer on [{entry.task_id}]" if entry else "Nothing was running."


@tool()
async def log_time(
    ctx: Context,
    organisation_id: str,
    task_id: str,
    minutes: Annotated[int, Field(gt=0, le=24 * 60, description="How long, in minutes.")],
    note: Annotated[str | None, Field(description="Optional detail.")] = None,
) -> str:
    """Record time already spent on a task — for work already done, not a
    live timer. `read` on the task is enough."""
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        org = await _org(db, user, organisation_id)
        try:
            entry = await time_tracking.log_manual(
                db, org, user, uuid.UUID(task_id), minutes=minutes, note=note
            )
        except Exception as exc:
            raise Denied("No such task, or you can't see it.") from exc
    return f"Logged {minutes}m on [{entry.task_id}]"


def _as_notification_id(notification_id: str) -> uuid.UUID:
    """A notification id, or a refusal — the same job `_as_task_id` does, and
    for the same reason: a malformed string would otherwise leave the module
    as an unhandled `ValueError` and reach the caller as a bare
    `Error executing tool …` with nothing to act on."""
    try:
        return uuid.UUID(notification_id)
    except ValueError as exc:
        raise Denied("No such notification. It is not in your inbox.") from exc


@tool()
async def mark_notification_read(ctx: Context, notification_id: str) -> str:
    """Mark one notification in your own inbox as read — the tick in the web
    app's own list, and what takes the bell's count down by one. Ids come
    from `notifications`.

    **Your inbox only**, and not because of a check bolted on here: the row
    is looked up by id *and* user, so somebody else's notification is simply
    not found — which is the same answer an id that never existed gets, and
    the right one, since a refusal must not confirm that a stranger's
    notification exists.

    Read is a fact about you rather than about the thing notified: nobody
    else can see it, nothing is deleted, and the notification stays in the
    inbox as history. `delete` exists in the service and deliberately has no
    tool — throwing away somebody's record of what happened is not a thing to
    do on an inference, and the web app's own trash button is one click away
    for the times it is meant.

    Marking read **is idempotent**: one already read says so and changes
    nothing.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    nid = _as_notification_id(notification_id)
    async with SessionLocal() as db:
        found = await notifications_service.mark_read(db, user, nid)
        if found is None:
            raise Denied("No such notification. It is not in your inbox.")
        row, was_unread = found
        unread = await notifications_service.unread_count(db, user)
    # What it was, not just that it worked: a caller that has just marked
    # something read by id has no list in front of it and nothing else to
    # check the id against.
    verb = "Marked read" if was_unread else "Already read"
    return f"{verb}: [{row.id}] {row.title} — {unread} unread left."


@tool()
async def mark_all_notifications_read(ctx: Context) -> str:
    """Mark your whole inbox read, across every organisation — the web app's
    own "Mark all read", and what empties the bell in one go.

    **Ask before using this.** Every other tool here that ends something
    (`close_task`, `unplan_task`) is one thing at a time and nameable; this
    one clears a list the person has not seen, and "you had nothing worth
    reading" is exactly the judgement to leave to them. Mark the ones you
    were asked about by id and say what the rest were.

    Answers with how many were unread, so an empty inbox is distinguishable
    from a full one that has just been emptied.
    """
    user, tok = await _caller(ctx)
    _require_write(tok)
    async with SessionLocal() as db:
        cleared = await notifications_service.mark_all_read(db, user)
    if cleared == 0:
        return "Nothing was unread."
    return f"Marked {cleared} notification(s) read. Nothing unread now."


def _require_write(principal: _Principal) -> None:
    """The one place a read-only credential is turned away — same rule,
    same wording, `tokens_service.require_write` already states for a
    personal access token; inlined here since `_Principal` is what every
    tool actually holds now, regardless of which credential shape verified
    it."""
    if principal.scope != SCOPE_WRITE:
        raise Denied(
            "This credential is read-only. Create a token with write access, or "
            "authorize with write scope, if you want the assistant to change anything."
        )


async def _member_by_email(db, org, email: str | None) -> uuid.UUID | None:
    """A person by the address somebody said out loud, or a refusal naming it.

    Only people who have actually joined: an outstanding invitation is not a
    member, so offering one would be offering a choice every write tool then
    turns down.

    Deliberately not "invite them if they're missing": an assistant quietly
    adding people to an organisation is not a thing anybody asked for.
    """
    if not email:
        return None
    found = await organisations_service.active_member_id_by_email(
        db, org.organisation.id, email
    )
    if found is None:
        raise Denied(f"{email} is not a member of this organisation.")
    return found


__all__ = ["mcp"]
