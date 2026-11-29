"""Intake: paste a messy list, get a proposal, confirm it, get tasks.

The job a person does by hand after a meeting or at the start of a week —
twenty loose lines, one per thing, across every organisation they work in —
turned into two requests:

1. **`propose`** reads the text and answers, for every line, *where it
   probably goes* (organisation, project, priority, maybe who it waits on)
   and *whether it already exists*. Nothing is written.
2. **`commit`** takes the rows the person kept — edited or not — and does
   them: create a task, comment on an existing one, or just note that it
   came up again.

Two requests rather than one because the proposal is a guess, and a guess
that has already created twenty tasks is one you clean up by hand.

## Cross-organisation, and yours alone

Like sparks, there is no organisation in the URL: the whole point is a list
that hasn't been sorted yet. What is proposed is bounded by what the caller
could do anyway — organisations they're an active member of (suspended ones
left out), projects they could *write* to (`tasks.create`'s own rule), tasks
they can see. `commit` re-resolves every row through the ordinary services
(`tasks.create`, `conversations.post`, `tasks.context_for`) rather than
trusting the proposal, so a hand-written request gets exactly the checks a
form would.

## How a line is placed

**By what you already have, first.** Every line is searched against the
tasks the caller can see in each organisation, with recall's own two halves
(`recall.text_stmt`, `recall.meaning_stmt` — trigram and, when embeddings
are on, meaning). That one search answers both questions at once: a close
match is a probable duplicate, and a looser one says which organisation and
project work like this usually lands in. That is the whole fallback when no
language model is configured, and it is a decent one for anybody whose
organisations do different kinds of work.

**Then by a language model, when there is one** (`services/llm.py`). It is
shown each organisation's name and `description` — the free text an admin
writes for exactly this — the projects the caller can write to, the people
in it, and each line with its similar tasks, and asked to choose. Everything
it answers is checked against what was offered (`apply_model_answer`): an
id it made up, a project in the wrong organisation, a "duplicate" that
wasn't among the candidates are dropped, not trusted. It refers to things by
short aliases (`o1`, `p3`, `t7`) rather than UUIDs, because a small model
copies a 36-character id wrong often enough to matter.

## "You keep bringing this one up"

`intake_mentions` gets a row every time a committed line pointed at a task —
the task it created, or the existing one it was matched to. The proposal
counts them per candidate, and from `NAG_AFTER` previous mentions on, the
screen stops saying "this already exists" and starts saying "you have
raised this N times — look at it". Counted per person: it is your own
habit being reflected back, not something a colleague is told.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher

from fastapi import HTTPException
from fastapi import status as http_status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IntakeMention, OrganisationMember, Project, Task, User
from app.models.intake import MAX_LINE_LENGTH
from app.models.organisation import STATUS_ACTIVE
from app.models.task import PRIORITIES, PRIORITY_NORMAL
from app.services import access, llm, richtext
from app.services import conversations as conversations_service
from app.services import embeddings as embeddings_service
from app.services import organisations as orgs_service
from app.services import recall as recall_service
from app.services import search as search_service
from app.services import tasks as tasks_service
from app.services.organisations import OrgContext

# A paste longer than this is a document, not a list.
MAX_TEXT_LENGTH = 50_000
MAX_ITEMS = 100
# `tasks.title` is String(300); a title much past this is a paragraph that
# lost its line break.
TITLE_LENGTH = 200

# Similar tasks shown per line, across every organisation.
CANDIDATES_PER_ITEM = 3
# Over this, a candidate is proposed as "the same task" without a model to
# confirm it. Strict on purpose: a false "already exists" hides a line from
# being created, while a missed one only costs a duplicate somebody notices.
# The meaning threshold is cosine similarity, the text one trigram
# word-similarity on the title — measured against embeddinggemma; see
# `.claude/rules/intake.md`.
DUPLICATE_MEANING = 0.68
DUPLICATE_TEXT = 0.75
# Below both of these, a model calling two lines "the same task" is
# overruled. A small local model will pair two unrelated lines that share a
# number or a client name, and a wrong "already exists" quietly turns a new
# task into a comment on an old one.
DUPLICATE_FLOOR_MEANING = 0.55
DUPLICATE_FLOOR_TEXT = 0.6
# A looser match still says where work like this lives.
PLACEMENT_MEANING = 0.50
PLACEMENT_TEXT = 0.45

# From this many earlier mentions, "already exists" becomes "look at it".
NAG_AFTER = 2

# Lines per language-model request. Long lists are split and asked in
# parallel, so a 60-line paste doesn't wait for one enormous answer.
MODEL_BATCH = 20
MEMBERS_SHOWN = 60
DESCRIPTION_SHOWN = 400

ACTIONS = ("create", "comment", "mention")


# --- pure: reading the paste ------------------------------------------------------

_BULLET = re.compile(r"^\s*(?:[-*•·▪◦]|\d{1,3}[.)]|\[[ xX]?\])\s+")
# Title and detail on one line: "Fix the export — it times out on big orgs".
# Spaced dashes and a spaced pipe only: a bare hyphen is inside too many
# ordinary words, and a colon starts too many titles ("Ads: new campaign").
_SPLIT = re.compile(r"\s+(?:--|—|–|-|\|)\s+")


@dataclass
class Item:
    title: str
    description: str | None
    #: The text as pasted, for the comment that quotes it and for the
    #: mention row that remembers it.
    line: str


def _strip_bullet(line: str) -> str:
    return _BULLET.sub("", line, count=1).strip()


def _shorten(title: str, description: str | None) -> tuple[str, str | None]:
    """A title past `TITLE_LENGTH` is cut at the last sentence or word end
    inside it, and the rest moves to the front of the description — nothing
    the person wrote is dropped."""
    if len(title) <= TITLE_LENGTH:
        return title, description
    cut = max(title.rfind(". ", 0, TITLE_LENGTH), title.rfind(" ", 0, TITLE_LENGTH))
    if cut < TITLE_LENGTH // 2:
        cut = TITLE_LENGTH
    head, rest = title[:cut].rstrip(" ."), title[cut:].strip()
    return head, "\n".join(p for p in (rest, description) if p) or None


def parse(text: str) -> list[Item]:
    """One item per unindented line; indented lines under it are its detail.

    Pure — `test_intake_rules.py` pins every shape. Bullets, numbers and
    checkbox brackets are stripped; a blank line ends an item's detail; a
    spaced dash or pipe splits a line into title and detail.
    """
    items: list[Item] = []
    current: Item | None = None
    for raw in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not raw.strip():
            current = None
            continue
        indented = raw[:1] in (" ", "\t")
        if indented and current is not None:
            detail = _strip_bullet(raw)
            current.description = (
                f"{current.description}\n{detail}" if current.description else detail
            )
            current.line = f"{current.line}\n{raw.strip()}"
            continue
        body = _strip_bullet(raw)
        if not body:
            continue
        parts = _SPLIT.split(body, maxsplit=1)
        title = parts[0].strip()
        description = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None
        if not title:
            title, description = description or body, None
        current = Item(title=title, description=description, line=raw.strip())
        items.append(current)
    for item in items:
        item.title, item.description = _shorten(item.title, item.description)
        item.line = item.line[:MAX_LINE_LENGTH]
    return items


_PRIORITY_WORDS = (
    ("critical", re.compile(r"\b(critical|prod(uction)? (is )?down|outage|krytyczn\w*)\b", re.I)),
    (
        "urgent",
        re.compile(r"(\basap\b|\burgent\w*|!!|\bpilne\b|\bpilnie\b|\btoday\b|\bdzi[śs]\b)", re.I),
    ),
    ("high", re.compile(r"\b(important|high priority|wa[żz]ne)\b", re.I)),
    ("low", re.compile(r"\b(someday|maybe|nice to have|low priority|kiedy[śs])\b", re.I)),
)


def guess_priority(text: str) -> str:
    """The fallback when there is no model: a few words people actually use
    for urgency, in English and Polish, else `normal`. Most lines say
    nothing about urgency, and `normal` is the honest reading of that."""
    for priority, pattern in _PRIORITY_WORDS:
        if pattern.search(text or ""):
            return priority
    return PRIORITY_NORMAL


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", (text or "").lower()))


def title_similarity(a: str, b: str) -> float:
    """How alike two titles are, 0 to 1, symmetric. Pure.

    Not the trigram score the text search *found* the candidate with: that
    one is `word_similarity` plus "starts with" and "contains" — built for
    ⌘K, where typing "deploy" should rank "Deploy leadflow" first. Asked
    "is this the same task?", the one-word line "deploy" contained in a title
    would score 0.8 and claim every deploy anyone ever filed. Comparing the
    whole of both titles is what that question needs.
    """
    left, right = _words(a), _words(b)
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def nag(times_mentioned: int) -> bool:
    return times_mentioned >= NAG_AFTER


# --- the shapes a proposal is made of -----------------------------------------------


@dataclass
class OrgOption:
    ctx: OrgContext
    projects: list[Project]
    #: (user id, display name or email, email)
    members: list[tuple[uuid.UUID, str, str | None]]


@dataclass
class Candidate:
    task_id: uuid.UUID
    organisation_id: uuid.UUID
    title: str
    project_id: uuid.UUID | None = None
    project_name: str | None = None
    status: str = ""
    closed: bool = False
    text_score: float = 0.0
    meaning_score: float = 0.0
    times_mentioned: int = 0
    last_mentioned_at: datetime | None = None

    @property
    def score(self) -> float:
        return max(self.text_score, self.meaning_score)

    @property
    def strong(self) -> bool:
        return self.meaning_score >= DUPLICATE_MEANING or self.text_score >= DUPLICATE_TEXT

    @property
    def plausible(self) -> bool:
        """Close enough that a model may call it the same task."""
        return (
            self.meaning_score >= DUPLICATE_FLOOR_MEANING or self.text_score >= DUPLICATE_FLOOR_TEXT
        )

    @property
    def placing(self) -> bool:
        return self.meaning_score >= PLACEMENT_MEANING or self.text_score >= PLACEMENT_TEXT


@dataclass
class Proposal:
    index: int
    line: str
    title: str
    description: str | None
    organisation_id: uuid.UUID | None
    project_id: uuid.UUID | None
    priority: str
    action_required_user_id: uuid.UUID | None
    candidates: list[Candidate] = field(default_factory=list)
    #: The candidate this line most likely *is*, if any.
    match_task_id: uuid.UUID | None = None
    #: Why it was placed where it was — the model's few words, or a sentence
    #: naming the similar task the fallback went by.
    reason: str | None = None

    @property
    def match(self) -> Candidate | None:
        return next((c for c in self.candidates if c.task_id == self.match_task_id), None)


@dataclass
class ProposalResult:
    items: list[Proposal]
    options: list[OrgOption]
    #: Whether a language model placed these, and why not if it didn't.
    ai: bool
    ai_error: str | None
    #: Whether the similarity search ran by meaning as well as by text.
    semantic: bool


# --- reading what the caller may do ---------------------------------------------------


async def options_for(db: AsyncSession, user: User) -> list[OrgOption]:
    """Every organisation the caller works in, with the projects they could
    file a task into and the people in it. One `context_for` per
    organisation — a person is in a handful, never hundreds — and one
    statement each for projects and people."""
    out: list[OrgOption] = []
    for org, _role in await orgs_service.list_for_user(db, user):
        if org.suspended_at is not None:
            continue
        ctx = await orgs_service.context_for(db, org.id, user)
        rows = (
            await db.execute(
                access.visible_projects_stmt(user_id=user.id, org_id=org.id, org_role=ctx.role)
            )
        ).all()
        projects = [p for p, rank in rows if access.can_write(access.level_name(rank))]
        people = (
            await db.execute(
                select(User.id, User.display_name, User.email)
                .join(OrganisationMember, OrganisationMember.user_id == User.id)
                .where(
                    OrganisationMember.organisation_id == org.id,
                    OrganisationMember.status == STATUS_ACTIVE,
                )
                .order_by(func.coalesce(User.display_name, User.email))
            )
        ).all()
        members = [(uid, name or email or "Someone", email) for uid, name, email in people]
        out.append(OrgOption(ctx=ctx, projects=projects, members=members))
    return out


async def _similar(
    db: AsyncSession,
    user: User,
    options: list[OrgOption],
    items: list[Item],
    vectors: list[list[float]] | None,
) -> list[list[Candidate]]:
    """For each item, the closest tasks the caller can see, across every
    organisation, by text and (when there are vectors) by meaning.

    Closed tasks included: "you did this in March" is worth knowing too, and
    the screen says it's closed.
    """
    await search_service.apply_threshold(db)
    found: list[dict[uuid.UUID, Candidate]] = [{} for _ in items]
    for option in options:
        org_id = option.ctx.organisation.id
        base, columns, source_id = recall_service.task_base(user.id, option.ctx, [], True)
        for i, item in enumerate(items):
            q = search_service.normalise(item.title)
            if not q:
                continue
            bucket = found[i]
            for row in (
                await db.execute(recall_service.text_stmt(base, columns[:1], q, limit=3))
            ).all():
                c = bucket.setdefault(
                    row.id, Candidate(task_id=row.id, organisation_id=org_id, title=row.title)
                )
                c.text_score = max(c.text_score, title_similarity(item.title, row.title))
            if vectors is not None:
                stmt = recall_service.meaning_stmt(
                    base, source_id, "task", vectors[i], org_id=org_id, limit=3
                )
                for row in (await db.execute(stmt)).all():
                    c = bucket.setdefault(
                        row.id, Candidate(task_id=row.id, organisation_id=org_id, title=row.title)
                    )
                    c.meaning_score = max(c.meaning_score, float(row.score or 0))

    ranked = [sorted(b.values(), key=lambda c: -c.score)[:CANDIDATES_PER_ITEM] for b in found]
    ids = {c.task_id for cs in ranked for c in cs}
    if not ids:
        return ranked

    # One statement for the details, one for the counts — never one per row.
    details = {
        t.id: (t, name)
        for t, name in (
            await db.execute(
                select(Task, Project.name)
                .outerjoin(Project, Project.id == Task.project_id)
                .where(Task.id.in_(ids))
            )
        ).all()
    }
    counts = {
        task_id: (n, last)
        for task_id, n, last in (
            await db.execute(
                select(
                    IntakeMention.task_id,
                    func.count(),
                    func.max(IntakeMention.created_at),
                )
                .where(IntakeMention.user_id == user.id, IntakeMention.task_id.in_(ids))
                .group_by(IntakeMention.task_id)
            )
        ).all()
    }
    for cs in ranked:
        for c in cs:
            task, project_name = details[c.task_id]
            c.project_id = task.project_id
            c.project_name = project_name
            c.status = task.status
            c.closed = task.closed_at is not None
            c.times_mentioned, c.last_mentioned_at = counts.get(c.task_id, (0, None))
    return ranked


def place_by_similarity(
    item: Item,
    candidates: list[Candidate],
    options: list[OrgOption],
    default_org: uuid.UUID | None,
    index: int,
) -> Proposal:
    """The fallback, and the starting point a model's answer is applied to.

    Pure. A strong candidate is the match, and the line goes where it is; a
    looser one still says which organisation and project work like this
    lives in — but its project only if the caller could file into it.
    Otherwise: the organisation the caller was working in, no project.
    """
    writable = {p.id for o in options for p in o.projects}
    proposal = Proposal(
        index=index,
        line=item.line,
        title=item.title,
        description=item.description,
        organisation_id=default_org,
        project_id=None,
        priority=guess_priority(f"{item.title} {item.description or ''}"),
        action_required_user_id=None,
        candidates=candidates,
    )
    best = candidates[0] if candidates else None
    if best is not None and best.strong and not best.closed:
        proposal.match_task_id = best.task_id
    if best is not None and best.placing:
        proposal.organisation_id = best.organisation_id
        proposal.project_id = best.project_id if best.project_id in writable else None
        proposal.reason = f"Similar to “{best.title}”"
    return proposal


# --- the model ------------------------------------------------------------------------

SYSTEM_PROMPT = """You sort a person's pasted to-do notes into their task manager.

You get their organisations (each with a description of its work, the projects they can add
tasks to, and its people) and a list of items, each with existing tasks that look similar.
Decide for every item:

- organisation: alias of the organisation the item most likely belongs to. Required —
  never null; when unsure, give your best guess. Use the organisation and project names
  and descriptions, and where the similar tasks live.
- project: alias of a project in THAT organisation that clearly fits, else null.
- priority: one of critical, urgent, high, normal, low, very_low. "normal" unless the
  text itself signals urgency or unimportance.
- action_required: alias of a person in THAT organisation only when the text clearly says
  someone else has to do or answer it ("ask Anna…", "waiting on Piotr…"), else null.
- duplicate_of: alias of a task from that item's own "similar" list only when it is clearly
  the same piece of work, else null.
- title: a short, clear task title in the same language as the item. Keep the person's
  wording; fix only obvious typos. Never invent details, and never copy a similar
  task's title — if it is that task, say so in duplicate_of instead.
- description: further detail from the item, or null.
- reason: a few words on why you placed it there.

Refer to organisations, projects, people and tasks by their alias ("o1", "p2", "u3",
"t4"), never by name. Answer with JSON only, exactly this shape, one entry per item, same index:
{"items": [{"index": 0, "organisation": "o1", "project": null, "priority": "normal",
"action_required": null, "duplicate_of": null, "title": "...", "description": null,
"reason": "..."}]}"""


@dataclass
class Aliases:
    """What the model may refer to, by alias — and, for a model that answers
    with a name anyway (a small local one does, often), by its name too."""

    org: dict[str, uuid.UUID] = field(default_factory=dict)
    project: dict[str, tuple[uuid.UUID, uuid.UUID]] = field(default_factory=dict)
    person: dict[str, tuple[uuid.UUID, uuid.UUID]] = field(default_factory=dict)
    task: dict[str, uuid.UUID] = field(default_factory=dict)
    org_names: dict[str, uuid.UUID] = field(default_factory=dict)
    project_names: dict[tuple[uuid.UUID, str], uuid.UUID] = field(default_factory=dict)
    person_names: dict[tuple[uuid.UUID, str], uuid.UUID] = field(default_factory=dict)

    def resolve_org(self, value) -> uuid.UUID | None:
        key = _key(value)
        return self.org.get(key) or self.org_names.get(key)

    def resolve_project(self, value, org_id: uuid.UUID) -> uuid.UUID | None:
        """Only ever a project in `org_id` — a project from another
        organisation is no answer at all."""
        key = _key(value)
        found = self.project.get(key)
        if found is not None:
            return found[1] if found[0] == org_id else None
        return self.project_names.get((org_id, key))

    def resolve_person(self, value, org_id: uuid.UUID) -> uuid.UUID | None:
        key = _key(value)
        found = self.person.get(key)
        if found is not None:
            return found[1] if found[0] == org_id else None
        return self.person_names.get((org_id, key))


def _key(value) -> str:
    return " ".join(str(value).split()).lower() if value else ""


def _clip(text: str | None, n: int = DESCRIPTION_SHOWN) -> str | None:
    text = " ".join(
        (richtext.to_plain_text(text) if richtext.is_html(text) else text or "").split()
    )
    return (text[:n] + "…" if len(text) > n else text) or None


def build_catalogue(options: list[OrgOption]) -> tuple[list[dict], Aliases]:
    """What the model is told about where things can go. Pure."""
    aliases = Aliases()
    orgs = []
    for oi, option in enumerate(options, start=1):
        org = option.ctx.organisation
        o_alias = f"o{oi}"
        aliases.org[o_alias] = org.id
        aliases.org_names[_key(org.name)] = org.id
        projects = []
        for project in option.projects:
            p_alias = f"p{len(aliases.project) + 1}"
            aliases.project[p_alias] = (org.id, project.id)
            aliases.project_names[(org.id, _key(project.name))] = project.id
            projects.append(
                {"alias": p_alias, "name": project.name, "description": _clip(project.description)}
            )
        people = []
        for uid, name, _email in option.members[:MEMBERS_SHOWN]:
            u_alias = f"u{len(aliases.person) + 1}"
            aliases.person[u_alias] = (org.id, uid)
            aliases.person_names[(org.id, _key(name))] = uid
            people.append({"alias": u_alias, "name": name})
        orgs.append(
            {
                "alias": o_alias,
                "name": org.name,
                "description": _clip(org.description, 1000),
                "projects": projects,
                "people": people,
            }
        )
    return orgs, aliases


def build_items(
    proposals: list[Proposal], options: list[OrgOption], aliases: Aliases
) -> list[dict]:
    """The lines, each with its similar tasks under aliases. Pure."""
    org_alias = {v: k for k, v in aliases.org.items()}
    project_names = {p.id: p.name for o in options for p in o.projects}
    out = []
    for p in proposals:
        similar = []
        for c in p.candidates:
            t_alias = f"t{len(aliases.task) + 1}"
            aliases.task[t_alias] = c.task_id
            similar.append(
                {
                    "alias": t_alias,
                    "title": c.title,
                    "organisation": org_alias.get(c.organisation_id),
                    "project": c.project_name or project_names.get(c.project_id),
                    "closed": c.closed,
                    "similarity": round(c.score, 2),
                }
            )
        out.append(
            {
                "index": p.index,
                "text": p.line if p.line != p.title else p.title,
                "similar": similar,
            }
        )
    return out


def apply_model_answer(proposals: list[Proposal], answer: dict, aliases: Aliases) -> int:
    """Lay the model's choices over the fallback, keeping only what checks
    out. Pure; returns how many items the model actually placed.

    Every alias is looked up in what was offered; a project or a person must
    be in the organisation chosen for that same item; a duplicate must be one
    of that item's own candidates. Anything else is dropped and the
    fallback's value stands — a model is a suggestion box, not an authority.
    """
    by_index = {p.index: p for p in proposals}
    placed = 0
    entries = answer.get("items") if isinstance(answer, dict) else None
    if not isinstance(entries, list):
        return 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            proposal = by_index.get(int(entry.get("index")))
        except (TypeError, ValueError):
            continue
        if proposal is None:
            continue
        org_id = aliases.resolve_org(entry.get("organisation"))
        if org_id is not None:
            if org_id != proposal.organisation_id:
                proposal.project_id = None
            proposal.organisation_id = org_id
            placed += 1
        # No usable organisation: the rest still applies, within the one the
        # fallback chose — a priority or a person is no less right for it.
        org_id = proposal.organisation_id

        # A project the model named, if it is in that organisation. Null
        # keeps the fallback's — a similar task's project, already reset
        # above if the organisation changed.
        project_id = aliases.resolve_project(entry.get("project"), org_id)
        if project_id is not None:
            proposal.project_id = project_id

        # Urgency the person wrote down ("ASAP", "pilne") outranks a model
        # that shrugged: a model's "normal" never overwrites a word-based
        # guess, but any other answer of its own does.
        priority = entry.get("priority")
        if priority in PRIORITIES and (
            priority != PRIORITY_NORMAL or proposal.priority == PRIORITY_NORMAL
        ):
            proposal.priority = priority

        proposal.action_required_user_id = aliases.resolve_person(
            entry.get("action_required"), org_id
        )

        duplicate = aliases.task.get(_key(entry.get("duplicate_of")))
        chosen = next((c for c in proposal.candidates if c.task_id == duplicate), None)
        if chosen is not None and chosen.plausible and not chosen.closed:
            proposal.match_task_id = chosen.task_id

        title = entry.get("title")
        if isinstance(title, str) and title.strip():
            # A title copied from one of the candidates is the model saying
            # "it's that one" in the wrong field. Take it as the match, and
            # keep the person's own words as the title.
            copied = next((c for c in proposal.candidates if _key(c.title) == _key(title)), None)
            if copied is not None and _key(title) != _key(proposal.title):
                if copied.plausible and not copied.closed:
                    proposal.match_task_id = proposal.match_task_id or copied.task_id
            elif len(title.strip()) <= len(proposal.title) * 1.3 + 10:
                # Tidied, not grown: a title that came back much longer has
                # had the description folded into it, which is what the
                # description is for.
                proposal.title = title.strip()[:TITLE_LENGTH]
        description = entry.get("description")
        if isinstance(description, str):
            proposal.description = description.strip() or proposal.description
        reason = entry.get("reason")
        if isinstance(reason, str) and reason.strip():
            proposal.reason = reason.strip()[:200]
    return placed


async def _ask_model(
    proposals: list[Proposal], options: list[OrgOption]
) -> tuple[bool, str | None]:
    catalogue, aliases = build_catalogue(options)
    batches = [proposals[i : i + MODEL_BATCH] for i in range(0, len(proposals), MODEL_BATCH)]
    prompts = [
        json.dumps(
            {"organisations": catalogue, "items": build_items(batch, options, aliases)},
            ensure_ascii=False,
        )
        for batch in batches
    ]
    answers = await asyncio.gather(*(llm.complete_json(SYSTEM_PROMPT, p) for p in prompts))
    placed, error = 0, None
    for data, reason in answers:
        if data is None:
            error = error or reason
            continue
        placed += apply_model_answer(proposals, data, aliases)
    if placed == 0:
        return False, error or "the language model didn't place anything"
    return True, error


# --- propose ---------------------------------------------------------------------------


async def propose(
    db: AsyncSession, user: User, *, text: str, organisation_id: uuid.UUID | None = None
) -> ProposalResult:
    """Read the paste and answer where each line probably goes. Writes
    nothing. `organisation_id` is the one the caller was working in — the
    fallback when nothing points anywhere else."""
    if len(text or "") > MAX_TEXT_LENGTH:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="that's too much text to sort at once",
        )
    items = parse(text)
    if not items:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="paste at least one line",
        )
    if len(items) > MAX_ITEMS:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"that's {len(items)} lines — paste at most {MAX_ITEMS} at a time",
        )
    options = await options_for(db, user)
    if not options:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="you aren't in any organisation to file tasks into",
        )
    org_ids = [o.ctx.organisation.id for o in options]
    default_org = organisation_id if organisation_id in org_ids else org_ids[0]

    vectors = None
    if await embeddings_service.available(db):
        vectors = await embeddings_service.embed_queries([i.title for i in items])
    candidates = await _similar(db, user, options, items, vectors)

    proposals = [
        place_by_similarity(item, cands, options, default_org, index)
        for index, (item, cands) in enumerate(zip(items, candidates, strict=True))
    ]

    ai, ai_error = False, None
    if llm.available():
        ai, ai_error = await _ask_model(proposals, options)

    # A line that matched an existing task goes where that task is, whatever
    # placed it: the useful default for it is a comment, and a comment lives
    # on the task.
    for p in proposals:
        match = p.match
        if match is not None:
            p.organisation_id = match.organisation_id
            p.project_id = match.project_id
    return ProposalResult(
        items=proposals, options=options, ai=ai, ai_error=ai_error, semantic=vectors is not None
    )


# --- commit -----------------------------------------------------------------------------


@dataclass
class Row:
    action: str
    organisation_id: uuid.UUID
    line: str
    title: str | None = None
    description: str | None = None
    project_id: uuid.UUID | None = None
    priority: str = PRIORITY_NORMAL
    action_required_user_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    comment: str | None = None


@dataclass
class Outcome:
    index: int
    ok: bool
    action: str
    task_id: uuid.UUID | None = None
    organisation_id: uuid.UUID | None = None
    title: str | None = None
    error: str | None = None


def default_comment(line: str) -> str:
    quoted = "\n".join(f"> {part}" for part in line.splitlines() if part.strip())
    return f"This came up again:\n\n{quoted}"


def _description_html(text: str | None) -> str | None:
    """Plain text as pasted, as the sanitised HTML a description is stored as.
    Markdown, because a pasted list already is — `- a` sub-bullets render as
    a list rather than a run-on paragraph."""
    text = (text or "").strip()
    return richtext.from_markdown(text) if text else None


async def _mention(db: AsyncSession, user: User, task_id: uuid.UUID, line: str) -> None:
    db.add(IntakeMention(user_id=user.id, task_id=task_id, line=(line or "")[:MAX_LINE_LENGTH]))
    await db.commit()


async def commit(
    db: AsyncSession, user: User, rows: list[Row], *, via: str | None = None
) -> list[Outcome]:
    """Do each row, independently, and say how each went.

    **Not one transaction**, on purpose: each row goes through the service a
    form would use (`tasks.create`, `conversations.post`), which commits and
    notifies as it goes. One row being refused — a project shared away in the
    minute since the proposal — must not cost the other nineteen, and the
    per-row outcome is what lets the screen show exactly which one to fix.

    `via` is the MCP credential's name, carried onto any comment exactly as
    the `comment` tool carries it — attribution, not authorship.
    """
    outcomes: list[Outcome] = []
    for index, row in enumerate(rows):
        outcome = Outcome(
            index=index, ok=False, action=row.action, organisation_id=row.organisation_id
        )
        try:
            if row.action not in ACTIONS:
                raise HTTPException(status_code=422, detail="unknown action")
            ctx = await orgs_service.context_for(db, row.organisation_id, user)
            if row.action == "create":
                task = await tasks_service.create(
                    db,
                    ctx,
                    user,
                    title=row.title or "",
                    description=_description_html(row.description),
                    project_id=row.project_id,
                    priority=row.priority,
                    action_required_user_id=row.action_required_user_id,
                )
                outcome.task_id, outcome.title = task.id, task.title
            else:
                if row.task_id is None:
                    raise HTTPException(status_code=422, detail="which task?")
                tctx = await tasks_service.context_for(db, ctx, row.task_id, user)
                if row.action == "comment":
                    thread = await conversations_service.for_task(
                        db, ctx, user, row.task_id, create=True
                    )
                    await conversations_service.post(
                        db,
                        ctx,
                        thread,
                        user,
                        body=(row.comment or "").strip() or default_comment(row.line),
                        via=via,
                    )
                outcome.task_id, outcome.title = tctx.task.id, tctx.task.title
            await _mention(db, user, outcome.task_id, row.line)
            outcome.ok = True
        except HTTPException as exc:
            # A refusal is raised before anything is added, but roll back
            # anyway so a half-built row can't ride along with the next
            # one's commit. Rolling back expires every loaded instance, the
            # caller included, and the next row reads `user.id` — so it is
            # loaded again here, inside an await, rather than lazily later
            # (MissingGreenlet; see the scheduler rule's note on refresh).
            await db.rollback()
            # Only if it belongs to this session: an MCP tool loads the
            # caller in a session of its own, which this rollback can't
            # expire and `refresh` refuses outright.
            if user in db:
                await db.refresh(user)
            outcome.error = str(exc.detail)
        outcomes.append(outcome)
    return outcomes
