"""Intake's pure rules: reading a paste, placing a line, trusting a model
only as far as what it was offered. No database."""

import uuid
from types import SimpleNamespace

from app.services import intake
from app.services.llm import extract_json


def _org(name="Acme", description=None):
    return SimpleNamespace(id=uuid.uuid4(), name=name, description=description)


def _option(org, projects=(), members=()):
    return intake.OrgOption(
        ctx=SimpleNamespace(organisation=org), projects=list(projects), members=list(members)
    )


def _project(name):
    return SimpleNamespace(id=uuid.uuid4(), name=name, description=None)


# --- parse ------------------------------------------------------------------------


def test_one_item_per_line_with_bullets_and_numbers_stripped():
    items = intake.parse("- fix login\n* renew cert\n3. call the bank\n[ ] order toner\n[x] done")
    assert [i.title for i in items] == [
        "fix login",
        "renew cert",
        "call the bank",
        "order toner",
        "done",
    ]


def test_indented_lines_are_the_item_above_s_description():
    items = intake.parse("Migrate leadflow\n  - move the db first\n  - then celery\nNext thing")
    assert len(items) == 2
    assert items[0].description == "move the db first\nthen celery"
    assert items[0].line == "Migrate leadflow\n- move the db first\n- then celery"
    assert items[1].description is None


def test_a_blank_line_ends_the_description():
    items = intake.parse("First\n  detail\n\n  stray indented line")
    assert [i.title for i in items] == ["First", "stray indented line"]


def test_a_spaced_dash_splits_title_from_detail_but_a_hyphen_doesnt():
    [a, b, c] = intake.parse(
        "Fix export — times out on big orgs\nRe-run e2e-tasks\nAds: new campaign | budget 2k"
    )
    assert (a.title, a.description) == ("Fix export", "times out on big orgs")
    assert (b.title, b.description) == ("Re-run e2e-tasks", None)
    assert (c.title, c.description) == ("Ads: new campaign", "budget 2k")


def test_a_long_title_moves_its_tail_to_the_description_without_losing_it():
    long = "word " * 80
    [item] = intake.parse(long)
    assert len(item.title) <= intake.TITLE_LENGTH
    assert (item.title + " " + item.description).split() == long.split()


def test_windows_line_endings_and_empty_input():
    assert [i.title for i in intake.parse("a\r\nb\r\n")] == ["a", "b"]
    assert intake.parse("   \n\n") == []


# --- small rules --------------------------------------------------------------------


def test_priority_is_normal_unless_the_words_say_otherwise():
    assert intake.guess_priority("rename the button") == "normal"
    assert intake.guess_priority("prod is down on lgforms") == "critical"
    assert intake.guess_priority("ASAP send the invoice") == "urgent"
    assert intake.guess_priority("pilne: faktura") == "urgent"
    assert intake.guess_priority("maybe try dark mode") == "low"


def test_title_similarity_is_whole_title_not_contains():
    assert intake.title_similarity("Renew passbolt cert", "renew Passbolt cert!") == 1.0
    # One word inside a long title is not the same task.
    assert intake.title_similarity("deploy", "Deploy leadflow to the new droplet") < 0.5


def test_nag_threshold():
    assert not intake.nag(0)
    assert not intake.nag(intake.NAG_AFTER - 1)
    assert intake.nag(intake.NAG_AFTER)


def test_extract_json_finds_the_object_in_what_a_model_actually_says():
    assert extract_json('{"items": []}') == {"items": []}
    assert extract_json('Sure!\n```json\n{"items": [1]}\n```') == {"items": [1]}
    assert extract_json('Here: {"a": 1} hope that helps') == {"a": 1}
    assert extract_json("no json here") is None
    assert extract_json("[1, 2]") is None


# --- placing by similarity ---------------------------------------------------------------


def _candidate(org, project=None, *, meaning=0.0, text=0.0, closed=False):
    return intake.Candidate(
        task_id=uuid.uuid4(),
        organisation_id=org.id,
        title="x",
        project_id=project.id if project else None,
        meaning_score=meaning,
        text_score=text,
        closed=closed,
    )


def test_nothing_similar_goes_to_the_default_organisation_with_no_project():
    a, b = _org("A"), _org("B")
    p = intake.place_by_similarity(
        intake.Item("t", None, "t"), [], [_option(a), _option(b)], b.id, 0
    )
    assert (p.organisation_id, p.project_id, p.match_task_id) == (b.id, None, None)


def test_a_strong_open_match_is_the_match_and_decides_placement():
    a, b = _org("A"), _org("B")
    proj = _project("Ads")
    c = _candidate(a, proj, meaning=0.9)
    p = intake.place_by_similarity(
        intake.Item("t", None, "t"), [c], [_option(a, [proj]), _option(b)], b.id, 0
    )
    assert p.match_task_id == c.task_id
    assert (p.organisation_id, p.project_id) == (a.id, proj.id)


def test_a_closed_task_places_but_is_never_the_match():
    a = _org()
    c = _candidate(a, meaning=0.95, closed=True)
    p = intake.place_by_similarity(intake.Item("t", None, "t"), [c], [_option(a)], a.id, 0)
    assert p.match_task_id is None


def test_a_project_you_cant_write_to_is_not_proposed():
    a = _org()
    unwritable = _project("Theirs")
    c = _candidate(a, unwritable, meaning=0.7)
    p = intake.place_by_similarity(intake.Item("t", None, "t"), [c], [_option(a)], a.id, 0)
    assert (p.organisation_id, p.project_id) == (a.id, None)


# --- the model's answer is checked, not trusted ------------------------------------------


def _setup():
    a, b = _org("A"), _org("B")
    pa, pb = _project("A-proj"), _project("B-proj")
    ua, ub = uuid.uuid4(), uuid.uuid4()
    options = [
        _option(a, [pa], [(ua, "Anna", None)]),
        _option(b, [pb], [(ub, "Bob", None)]),
    ]
    cand = _candidate(a, pa, meaning=0.6)
    proposal = intake.place_by_similarity(
        intake.Item("orig", None, "orig"), [cand], options, a.id, 0
    )
    _catalogue, aliases = intake.build_catalogue(options)
    intake.build_items([proposal], options, aliases)
    return a, b, pa, pb, ua, ub, cand, proposal, aliases


def test_a_valid_answer_is_applied():
    a, b, pa, pb, ua, ub, cand, proposal, aliases = _setup()
    placed = intake.apply_model_answer(
        [proposal],
        {
            "items": [
                {
                    "index": 0,
                    "organisation": "o2",
                    "project": "p2",
                    "priority": "urgent",
                    "action_required": "u2",
                    "duplicate_of": None,
                    "title": "Orig.",
                    "reason": "B's kind of work",
                }
            ]
        },
        aliases,
    )
    assert placed == 1
    assert (proposal.organisation_id, proposal.project_id) == (b.id, pb.id)
    assert proposal.action_required_user_id == ub
    assert proposal.priority == "urgent"
    assert proposal.title == "Orig."


def test_a_project_or_person_from_another_organisation_is_dropped():
    a, b, pa, pb, ua, ub, cand, proposal, aliases = _setup()
    intake.apply_model_answer(
        [proposal],
        {"items": [{"index": 0, "organisation": "o2", "project": "p1", "action_required": "u1"}]},
        aliases,
    )
    assert proposal.organisation_id == b.id
    assert proposal.project_id is None
    assert proposal.action_required_user_id is None


def test_made_up_aliases_and_bad_priorities_change_nothing():
    a, b, pa, pb, ua, ub, cand, proposal, aliases = _setup()
    placed = intake.apply_model_answer(
        [proposal],
        {"items": [{"index": 0, "organisation": "o9", "priority": "whenever"}]},
        aliases,
    )
    assert placed == 0
    assert proposal.organisation_id == a.id
    assert proposal.priority == "normal"


def test_a_duplicate_must_be_one_of_the_item_s_own_candidates():
    a, b, pa, pb, ua, ub, cand, proposal, aliases = _setup()
    intake.apply_model_answer(
        [proposal], {"items": [{"index": 0, "organisation": "o1", "duplicate_of": "t1"}]}, aliases
    )
    assert proposal.match_task_id == cand.task_id
    proposal.match_task_id = None
    aliases.task["t99"] = uuid.uuid4()
    intake.apply_model_answer(
        [proposal], {"items": [{"index": 0, "organisation": "o1", "duplicate_of": "t99"}]}, aliases
    )
    assert proposal.match_task_id is None


def test_garbage_answers_are_ignored():
    *_, proposal, aliases = _setup()
    for junk in ({}, {"items": "no"}, {"items": [None, 3, {"index": "x"}]}):
        assert intake.apply_model_answer([proposal], junk, aliases) == 0


def test_names_work_where_aliases_were_asked_for():
    a, b, pa, pb, ua, ub, cand, proposal, aliases = _setup()
    intake.apply_model_answer(
        [proposal],
        {
            "items": [
                {"index": 0, "organisation": "b", "project": "B-PROJ", "action_required": "Bob"}
            ]
        },
        aliases,
    )
    assert (proposal.organisation_id, proposal.project_id) == (b.id, pb.id)
    assert proposal.action_required_user_id == ub


def test_no_organisation_still_applies_the_rest_within_the_fallback_one():
    a, b, pa, pb, ua, ub, cand, proposal, aliases = _setup()
    placed = intake.apply_model_answer(
        [proposal],
        {"items": [{"index": 0, "organisation": None, "priority": "low", "action_required": "u1"}]},
        aliases,
    )
    assert placed == 0
    assert proposal.organisation_id == a.id
    assert (proposal.priority, proposal.action_required_user_id) == ("low", ua)


def test_a_title_copied_from_a_candidate_is_read_as_the_match():
    a, b, pa, pb, ua, ub, cand, proposal, aliases = _setup()
    intake.apply_model_answer(
        [proposal], {"items": [{"index": 0, "organisation": "o1", "title": "X"}]}, aliases
    )
    assert proposal.match_task_id == cand.task_id
    assert proposal.title == "orig"


def test_a_model_s_normal_never_overrides_urgency_the_person_wrote():
    a, b, pa, pb, ua, ub, cand, proposal, aliases = _setup()
    proposal.priority = "urgent"  # what guess_priority found in "ASAP"
    intake.apply_model_answer(
        [proposal], {"items": [{"index": 0, "organisation": "o1", "priority": "normal"}]}, aliases
    )
    assert proposal.priority == "urgent"
    intake.apply_model_answer(
        [proposal], {"items": [{"index": 0, "organisation": "o1", "priority": "low"}]}, aliases
    )
    assert proposal.priority == "low"


def test_a_model_s_duplicate_needs_some_similarity_behind_it():
    a, b, pa, pb, ua, ub, cand, proposal, aliases = _setup()
    cand.meaning_score = 0.3
    intake.apply_model_answer(
        [proposal], {"items": [{"index": 0, "organisation": "o1", "duplicate_of": "t1"}]}, aliases
    )
    assert proposal.match_task_id is None


def test_a_title_the_model_grew_is_not_taken():
    a, b, pa, pb, ua, ub, cand, proposal, aliases = _setup()
    proposal.title = "Order mooring lines"
    grown = "Order mooring lines - 12mm, two of them, before the spring launch"
    intake.apply_model_answer(
        [proposal], {"items": [{"index": 0, "organisation": "o1", "title": grown}]}, aliases
    )
    assert proposal.title == "Order mooring lines"
    intake.apply_model_answer(
        [proposal],
        {"items": [{"index": 0, "organisation": "o1", "title": "Order mooring lines."}]},
        aliases,
    )
    assert proposal.title == "Order mooring lines."


# --- where one task ends and the next begins ------------------------------------------


def _shape(text):
    return [(i.title, i.description) for i in intake.parse(text)]


def test_a_divider_groups_a_title_with_its_description():
    assert _shape(
        "Migrate leadflow\nThe old droplet is out of disk.\nCheck backups after.\n"
        "---\nAsk Anna for invoices\nboth companies\n***\nRenew cert"
    ) == [
        ("Migrate leadflow", "The old droplet is out of disk.\nCheck backups after."),
        ("Ask Anna for invoices", "both companies"),
        ("Renew cert", None),
    ]


def test_two_blank_lines_group_like_a_divider():
    assert _shape(
        "Fix the export\nIt times out on big orgs\n\n\nOrder flour\n\n\nCall the bank"
    ) == [
        ("Fix the export", "It times out on big orgs"),
        ("Order flour", None),
        ("Call the bank", None),
    ]


def test_a_single_blank_line_groups_only_what_reads_as_a_note():
    assert _shape(
        "Fix login bug\nSafari users get logged out after five minutes.\n\n"
        "Deploy leadflow\nAsk Anna for invoices\n\nOrder toner"
    ) == [
        ("Fix login bug", "Safari users get logged out after five minutes."),
        ("Deploy leadflow", None),
        ("Ask Anna for invoices", None),
        ("Order toner", None),
    ]


def test_a_block_of_bullets_is_a_list_and_bullets_under_a_title_are_its_description():
    assert _shape("- fix a\n- fix b\n\n- fix c") == [
        ("fix a", None),
        ("fix b", None),
        ("fix c", None),
    ]
    assert _shape("Website relaunch\n- new hero\n- fix footer\n\nNewsletter\n- draft") == [
        ("Website relaunch", "- new hero\n- fix footer"),
        ("Newsletter", "- draft"),
    ]


def test_a_plain_list_stays_one_task_per_line():
    assert _shape(
        "Fix login bug\nDeploy leadflow\nRenew the passbolt, leadflow and geotool certs"
    ) == [
        ("Fix login bug", None),
        ("Deploy leadflow", None),
        ("Renew the passbolt, leadflow and geotool certs", None),
    ]


def test_a_sentence_or_a_lower_case_line_under_an_item_is_its_detail():
    assert _shape(
        "Fix login bug\nUsers on Safari get logged out after five minutes, probably the cookie.\n"
        "Deploy leadflow\nthen restart the workers"
    ) == [
        (
            "Fix login bug",
            "Users on Safari get logged out after five minutes, probably the cookie.",
        ),
        ("Deploy leadflow", "then restart the workers"),
    ]


def test_folding_what_the_model_says_continues_the_item_before():
    a = _org()
    items = intake.parse("Fix login\nSafari only\nDeploy\nOther")
    ps = [intake.place_by_similarity(it, [], [_option(a)], a.id, i) for i, it in enumerate(items)]
    ps[0].continues = True  # nothing before it: stays
    ps[1].continues = True
    ps[3].continues = True
    ps[3].match_task_id = uuid.uuid4()  # an existing task is a task, whatever the model says
    ps[2].continues = True
    ps[2].description = "its own detail"  # written as a task: title with detail
    out = intake.fold_continuations(ps)
    assert [p.title for p in out] == ["Fix login", "Deploy", "Other"]
    assert out[0].description == "Safari only"
    assert [p.index for p in out] == [0, 1, 2]


def test_a_list_written_in_lower_case_is_still_a_list():
    assert _shape("buy milk\ncall mom\n\nfix bike") == [
        ("buy milk", None),
        ("call mom", None),
        ("fix bike", None),
    ]


def test_a_rewritten_title_or_description_is_not_taken():
    a, b, pa, pb, ua, ub, cand, proposal, aliases = _setup()
    proposal.title, proposal.description = "Order mooring lines", "12mm, two of them"
    intake.apply_model_answer(
        [proposal],
        {
            "items": [
                {
                    "index": 0,
                    "organisation": "o1",
                    "title": "Buy rope for the boat",
                    "description": "Purchase two 12mm lines.",
                }
            ]
        },
        aliases,
    )
    assert (proposal.title, proposal.description) == ("Order mooring lines", "12mm, two of them")


def test_the_person_s_rules_ride_after_the_format_and_only_when_written():
    assert intake.system_prompt(None) == intake.SYSTEM_PROMPT
    assert intake.system_prompt("   ") == intake.SYSTEM_PROMPT
    prompt = intake.system_prompt("Invoices always go to Finance.")
    assert prompt.startswith(intake.SYSTEM_PROMPT)
    assert "<rules>\nInvoices always go to Finance.\n</rules>" in prompt
    assert "JSON" in prompt.split("<rules>")[0].split(intake.SYSTEM_PROMPT)[1]
