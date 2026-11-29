"""Intake — paste a list, get a proposal, confirm it.

Cross-organisation like sparks and the inbox: `CurrentUser` is the only
dependency, and every organisation a row names is resolved through
`context_for` inside the service, the same as any other route would.

Thin: everything is in `services/intake.py`. Two endpoints, because the
proposal is a guess and nothing should exist until somebody has looked at it.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, DbSession
from app.models.intake import MAX_LINE_LENGTH
from app.models.task import PRIORITIES, PRIORITY_NORMAL
from app.services import intake as intake_service
from app.services import llm as llm_service

router = APIRouter(prefix="/intake", tags=["intake"])


class ProposeIn(BaseModel):
    text: str = Field(min_length=1, max_length=intake_service.MAX_TEXT_LENGTH)
    #: The organisation the caller was working in — where a line goes when
    #: nothing points anywhere else.
    organisation_id: uuid.UUID | None = None


class CandidateOut(BaseModel):
    task_id: str
    organisation_id: str
    title: str
    project_id: str | None
    project_name: str | None
    status: str
    closed: bool
    #: 0..1, the better of the text and meaning scores.
    score: float
    #: How many times you've brought this task up through intake before.
    times_mentioned: int
    last_mentioned_at: datetime | None


class ProposalOut(BaseModel):
    index: int
    line: str
    title: str
    description: str | None
    organisation_id: str | None
    project_id: str | None
    priority: str
    action_required_user_id: str | None
    candidates: list[CandidateOut]
    #: The existing task this line most likely is. When set, the screen
    #: defaults the row to a comment on it rather than a new task.
    match_task_id: str | None
    #: Previous mentions of the matched task, and whether that's enough
    #: times to say so loudly.
    times_mentioned: int
    nag: bool
    reason: str | None


class ProjectOption(BaseModel):
    id: str
    name: str


class PersonOption(BaseModel):
    id: str
    name: str
    email: str | None


class OrganisationOption(BaseModel):
    id: str
    name: str
    description: str | None
    #: Only projects you could file a task into — write access or better.
    projects: list[ProjectOption]
    people: list[PersonOption]


class ProposeOut(BaseModel):
    items: list[ProposalOut]
    organisations: list[OrganisationOption]
    #: Whether a language model placed these. False with no `ai_error` means
    #: none is configured; with one, it is configured and failed.
    ai: bool
    ai_error: str | None
    semantic: bool


def _candidate(c: intake_service.Candidate) -> CandidateOut:
    return CandidateOut(
        task_id=str(c.task_id),
        organisation_id=str(c.organisation_id),
        title=c.title,
        project_id=str(c.project_id) if c.project_id else None,
        project_name=c.project_name,
        status=c.status,
        closed=c.closed,
        score=round(c.score, 3),
        times_mentioned=c.times_mentioned,
        last_mentioned_at=c.last_mentioned_at,
    )


def _str(value) -> str | None:
    return str(value) if value else None


@router.post("/propose", response_model=ProposeOut)
async def propose(body: ProposeIn, user: CurrentUser, db: DbSession):
    """Where each line probably goes, and whether it already exists. Writes
    nothing."""
    result = await intake_service.propose(
        db, user, text=body.text, organisation_id=body.organisation_id
    )
    items = []
    for p in result.items:
        match = p.match
        times = match.times_mentioned if match else 0
        items.append(
            ProposalOut(
                index=p.index,
                line=p.line,
                title=p.title,
                description=p.description,
                organisation_id=_str(p.organisation_id),
                project_id=_str(p.project_id),
                priority=p.priority,
                action_required_user_id=_str(p.action_required_user_id),
                candidates=[_candidate(c) for c in p.candidates],
                match_task_id=_str(p.match_task_id),
                times_mentioned=times,
                nag=intake_service.nag(times),
                reason=p.reason,
            )
        )
    return ProposeOut(
        items=items,
        organisations=[
            OrganisationOption(
                id=str(o.ctx.organisation.id),
                name=o.ctx.organisation.name,
                description=o.ctx.organisation.description,
                projects=[ProjectOption(id=str(p.id), name=p.name) for p in o.projects],
                people=[
                    PersonOption(id=str(uid), name=name, email=email)
                    for uid, name, email in o.members
                ],
            )
            for o in result.options
        ],
        ai=result.ai,
        ai_error=result.ai_error,
        semantic=result.semantic,
    )


class RulesOrganisation(BaseModel):
    id: str
    name: str
    #: Left out of intake: not proposed, not searched, not shown to the model.
    ignored: bool


class RulesOut(BaseModel):
    #: Handed to the language model with every list you sort. Has no effect
    #: when none is configured — `ai_available` says which.
    instructions: str
    organisations: list[RulesOrganisation]
    ai_available: bool


class RulesIn(BaseModel):
    instructions: str = Field(default="", max_length=intake_service.MAX_INSTRUCTIONS)
    ignored_organisation_ids: list[uuid.UUID] = Field(default_factory=list)


async def _rules_out(db, user) -> RulesOut:
    return RulesOut(
        instructions=user.intake_instructions or "",
        organisations=[
            RulesOrganisation(id=str(org.id), name=org.name, ignored=ignored)
            for org, ignored in await intake_service.memberships(db, user)
        ],
        ai_available=llm_service.available(),
    )


@router.get("/rules", response_model=RulesOut)
async def get_rules(user: CurrentUser, db: DbSession):
    """Your own rules for intake: what the model is told every time, and
    which organisations are left out. Yours alone."""
    return await _rules_out(db, user)


@router.put("/rules", response_model=RulesOut)
async def put_rules(body: RulesIn, user: CurrentUser, db: DbSession):
    """Replace them, whole — the screen always sends both."""
    await intake_service.save_rules(
        db,
        user,
        instructions=body.instructions,
        ignored_organisation_ids=set(body.ignored_organisation_ids),
    )
    return await _rules_out(db, user)


class RowIn(BaseModel):
    """One row the person kept.

    - `create`: a new task from `title` (+ the rest) in `organisation_id`.
    - `comment`: a comment on `task_id` — `comment`, or a quote of `line`.
    - `mention`: nothing visible; only "this came up again" is remembered.
    """

    action: str = Field(pattern=f"^({'|'.join(intake_service.ACTIONS)})$")
    organisation_id: uuid.UUID
    line: str = Field(default="", max_length=MAX_LINE_LENGTH)
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=20_000)
    project_id: uuid.UUID | None = None
    priority: str = Field(default=PRIORITY_NORMAL, pattern=f"^({'|'.join(PRIORITIES)})$")
    action_required_user_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    comment: str | None = Field(default=None, max_length=10_000)


class CommitIn(BaseModel):
    rows: list[RowIn] = Field(min_length=1, max_length=intake_service.MAX_ITEMS)


class OutcomeOut(BaseModel):
    index: int
    ok: bool
    action: str
    task_id: str | None
    organisation_id: str | None
    title: str | None
    error: str | None


@router.post("/commit", response_model=list[OutcomeOut])
async def commit(body: CommitIn, user: CurrentUser, db: DbSession):
    """Do every row, each on its own — one refused row costs nobody the
    rest. Always 200; read each outcome's `ok`."""
    outcomes = await intake_service.commit(
        db, user, [intake_service.Row(**row.model_dump()) for row in body.rows]
    )
    return [
        OutcomeOut(
            index=o.index,
            ok=o.ok,
            action=o.action,
            task_id=_str(o.task_id),
            organisation_id=_str(o.organisation_id),
            title=o.title,
            error=o.error,
        )
        for o in outcomes
    ]
