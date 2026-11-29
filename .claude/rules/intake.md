---
paths:
  - "apps/api/src/app/services/intake.py"
  - "apps/api/src/app/services/llm.py"
  - "apps/api/src/app/models/intake.py"
  - "apps/api/src/app/api/routers/intake.py"
  - "apps/api/alembic/versions/0057_intake.py"
  - "apps/api/alembic/versions/0058_intake_rules.py"
  - "apps/api/tests/test_intake_rules.py"
  - "apps/web/src/views/Intake.tsx"
  - "scripts/e2e-intake.sh"
  - "e2e/tests/intake.spec.ts"
  - "apps/web/src/views/Help.tsx"
---

# Intake: a pasted list, sorted into tasks

Added 2026-11-29. Read the `services/intake.py` docstring first.

`/intake` takes free text — notes, a list, groups separated by dividers —
and proposes, per line: organisation, project, priority, maybe who it waits
on, and whether it **already exists**. Nothing is written until the person
saves the reviewed list. Two endpoints, `POST /intake/propose` (writes
nothing) and `POST /intake/commit` (does each kept row), both at the bare
root like sparks, because a list that hasn't been sorted has no
organisation yet. They are the REST surface the desktop app is meant to
use; the MCP tools `intake_propose` / `intake_commit` are the same two
halves for an assistant (see `mcp.md`). The Help page has a section.

## Where one task ends and the next begins

Reported the day it shipped: "it takes almost every line and makes a task
out of it, while some lines are just description of that task". The first
parser was one task per unindented line. `parse()` now reads structure,
strongest evidence first:

1. **A divider (`---`, `***`, `===`…) or two blank lines in a row** — the
   person grouped things. Each group is one task: first line the title, the
   rest its description, bullets kept so it renders as a list.
2. **Single blank lines** are weaker, so each paragraph is judged alone
   (`_is_note`): one task if a line after the first reads as detail — a
   sentence, 70+ characters, an indent, a bullet under a plain title, lower
   case under a capitalised title — otherwise still a list.
3. **No blank lines**: one task per line, but an indented line, a sentence
   of 45+ characters, a 120+ character line, or lower case under a
   capitalised title is the line above's detail.

A group that is nothing but bullets at one depth is a list either way. Lower
case only counts under a *capitalised* title, because people write whole
lists in lower case ("buy milk", "call mom"). A comma alone doesn't make a
sentence ("Renew the passbolt, leadflow and geotool certs" is a title).

**The model gets a say, guarded.** Each item carries `continues`, "this is
more detail about the item above"; `fold_continuations` folds it in — but
never the first item, never one matched to an existing task, and never one
with a description of its own (a title with detail under it was written as
a task). `qwen2.5:3b` folded "- Sand and varnish the keel — before the
spring launch" into the unrelated line above it until the last guard.

**The model may not reword.** Its title is taken only if it is the same
title tidied (`_tidied`: within ~15% of the length, ≥ 0.6 similar), and its
description only when the line had none. Before this it rewrote titles and
folded the description into them.

**The screen fixes the rest in one click each**: *merge into the task
above* (as description, or into the comment if that row is an existing
task) and *split into separate tasks* (each description line becomes a
row). The description shows under the title without a click, since whether
the grouping is right is the first thing to check.

## Things that are deliberate

**Every row starts kept.** The ask was "avoid clicking each task": you
untick and correct, you don't opt in. A matched line starts as a *comment*
on the existing task, not a new one.

**Commit is not one transaction.** Each row goes through the service a form
would (`tasks.create`, `conversations.post`, `tasks.context_for`), which
commits and notifies as it goes. A refused row comes back with `ok: false`
and the service's own reason; the screen keeps only the failed rows, with
the reason on each. `scripts/e2e-intake.sh` pins a read-only project and an
invisible task failing between two rows that succeed.

**After a refused row, `db.refresh(user)`.** The rollback expires every
loaded instance, the caller included, and the next row reads `user.id` —
lazily, outside an await, which is `MissingGreenlet`. Found by the e2e
suite returning a 500 halfway through a commit. Guarded by `user in db`,
because over MCP the caller belongs to a different session.

**The proposal is checked, not trusted** (`apply_model_answer`). The model
sees aliases (`o1`, `p3`, `u2`, `t7`), never UUIDs. A project or a person
outside the chosen organisation is dropped; a duplicate must be one of that
line's own candidates *and* clear a similarity floor
(`DUPLICATE_FLOOR_*`); names are accepted where aliases were asked for;
a null organisation keeps the fallback's and still applies the rest; a
model's `normal` never overwrites urgency the person wrote ("ASAP",
"pilne"); a title copied from a candidate is read as "it's that one"; a
title that came back much longer than the line is ignored (the description
had been folded into it). Every one of those was a real answer from
`qwen2.5:3b` in development, and each has a test in
`tests/test_intake_rules.py`.

**Duplicate scores are not ⌘K's scores.** Candidates are *found* with
recall's `text_stmt`/`meaning_stmt` (so access is in the statement, as
everywhere), but the text score used to decide "same task" is
`title_similarity` — whole title against whole title. ⌘K's score gives 0.8
to "contains", so the line "deploy" would have claimed every deploy task.

**Thresholds were measured against `embeddinggemma:300m`** (cosine, query
prefix on the line, document prefix on the task): paraphrases of the same
task scored 0.69–0.83, a related-but-different task 0.64, unrelated work
under 0.45. Hence `DUPLICATE_MEANING = 0.68`, `PLACEMENT_MEANING = 0.50`.
Another embedding model needs measuring again.

**"You keep bringing this up"** is `intake_mentions`: a row per committed
line that pointed at a task — created from it, commented on, or "just note
it". Counted per person only, never shown to anyone else
(`e2e-intake.sh`: "olga never sees alice's count"). `nag` is
`times_mentioned >= NAG_AFTER` (2 earlier mentions). Mentions made any
other way — a comment typed on the task screen — don't count: they say
nothing about the same thing turning up in your lists again.

**`organisations.description`** is the admin-written hint the model reads
("client work for Acme: landing pages, ads"), edited on the organisation's
Settings screen; same rank as renaming. `PATCH /organisations/{id}` now
takes `name` and/or `description`.

## Your own rules (2026-11-29)

The **Rules** button on `/intake` (`GET/PUT /intake/rules`) holds two
personal things that work differently on purpose:

- **Organisations switched off** — `organisation_members.intake_ignored`,
  on the membership for `notification_email`'s reason (it is "this person,
  in this organisation" and leaves with them). Exact and model-free:
  `options_for` skips the organisation before anything is searched, so it
  is never offered, never matched against, never shown to the model.
  Switching all of them off makes `propose` 422 with "turn one back on under
  Rules" rather than "you aren't in any organisation". An id for an
  organisation the caller isn't in matches no row and is ignored — the
  response lists what they *are* in.
- **Written rules** — `users.intake_instructions`, up to `MAX_INSTRUCTIONS`
  characters, appended by `system_prompt()` *after* the fixed prompt inside
  `<rules>`, framed as the person's own and told to keep the JSON shape, so
  "answer in prose" can't break parsing. Without a model they are stored
  and unused, and the dialog says so. Checked by hand against `qwen2.5:3b`:
  its reasons cited the rule, though it still got one alias wrong.

Both apply to the MCP `intake_propose` too, since it calls the same
`propose`.

## The language model is optional, like email

`LLM_URL` + `LLM_MODEL` (`services/llm.py`, any OpenAI-compatible
`/chat/completions`). Without them, placement is by similarity to the
caller's existing tasks plus `guess_priority`'s keyword list, and the
screen says so. With them configured but failing, the reason is on the
screen ("the AI didn't answer (… took too long)"), not only in the log.

**A local model on this Docker-on-Mac dev box needed `num_thread`.** The
bundled Ollama ran `qwen2.5:3b` at ~3 s/token because only the embedding
model gets a thread count from the compose entrypoint; a derived model
(`FROM qwen2.5:3b` / `PARAMETER num_thread 8`, created as `qwen2.5-3b-t8`)
answers a six-line paste in ~20 s. A 3B model is a smoke test, not the
product: it misfiles freely. Use a hosted model for real use.
