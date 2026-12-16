"""P1-22: an id in docs/BACKLOG.md or docs/DECISIONS.md is used once. 112ed97 reused a BACKLOG id unnoticed
(AGENT_LEDGER A9). A line that looks like an item or a heading but doesn't match the id format is a failure too,
so a malformed id is never skipped silently."""
import re
from pathlib import Path

from conftest import ROOT

BACKLOG_ITEM = re.compile(r"^- \[[ x~-]\] (P\d+-\d+) —")
BACKLOG_LOOSE = re.compile(r"^\s*- \[")
DECISION_HEADING = re.compile(r"^\*\*(D\d+) —")
DECISION_LOOSE = re.compile(r"^\*\*D")


def id_problems(text: str, strict: re.Pattern, loose: re.Pattern, doc: str) -> list[str]:
    """What is wrong with the ids in `text`: a repeated id (naming both line numbers), or a line that
    looks like an id line but doesn't match the format. Ids in prose are not looked at."""
    seen: dict[str, int] = {}
    problems = []
    for n, line in enumerate(text.splitlines(), 1):
        m = strict.match(line)
        if m is None:
            if loose.match(line):
                problems.append(f"{doc}:{n}: looks like an id line but does not match {strict.pattern}: {line[:60]!r}")
            continue
        if m.group(1) in seen:
            problems.append(f"{doc}: {m.group(1)} is used on line {seen[m.group(1)]} and again on line {n}")
        else:
            seen[m.group(1)] = n
    return problems


def docs_problems(docs: Path) -> list[str]:
    """Everything wrong with the ids in docs/BACKLOG.md and docs/DECISIONS.md under `docs`."""
    return (id_problems((docs / "BACKLOG.md").read_text(), BACKLOG_ITEM, BACKLOG_LOOSE, "BACKLOG.md")
            + id_problems((docs / "DECISIONS.md").read_text(), DECISION_HEADING, DECISION_LOOSE, "DECISIONS.md"))


def test_the_ids_in_the_current_docs_are_each_used_once():
    assert docs_problems(ROOT / "docs") == []


def test_the_current_docs_have_the_ids_the_checks_look_for():
    """So that the test above is not passing over nothing (a renamed format would match no line)."""
    backlog = (ROOT / "docs" / "BACKLOG.md").read_text().splitlines()
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text().splitlines()
    assert sum(bool(BACKLOG_ITEM.match(line)) for line in backlog) >= 40
    assert sum(bool(DECISION_HEADING.match(line)) for line in decisions) >= 30


GOOD_BACKLOG = "- [ ] P1-1 — first\n- [x] P1-2 — second\n"
GOOD_DECISIONS = "**D1 — Audio first.** text\n\n**D2 — Level.** text\n"


def write_docs(tmp_path, backlog=GOOD_BACKLOG, decisions=GOOD_DECISIONS) -> Path:
    (tmp_path / "BACKLOG.md").write_text(backlog)
    (tmp_path / "DECISIONS.md").write_text(decisions)
    return tmp_path


def test_good_docs_pass(tmp_path):
    assert docs_problems(write_docs(tmp_path)) == []


def test_a_repeated_decision_id_in_decisions_md_fails_the_docs_check(tmp_path):
    docs = write_docs(tmp_path, decisions=GOOD_DECISIONS + "**D1 — Again.** text\n")
    [problem] = docs_problems(docs)
    assert "DECISIONS.md" in problem and "D1" in problem and "line 1" in problem and "line 4" in problem


def test_a_repeated_backlog_id_in_backlog_md_fails_the_docs_check(tmp_path):
    [problem] = docs_problems(write_docs(tmp_path, backlog=GOOD_BACKLOG + "- [ ] P1-1 — again\n"))
    assert "BACKLOG.md" in problem and "P1-1" in problem and "line 1" in problem and "line 3" in problem


def test_a_repeated_backlog_id_fails_and_names_both_lines():
    text = "- [ ] P1-1 — first\n- [ ] P1-2 — second\n- [ ] P1-1 — again\n"
    [problem] = id_problems(text, BACKLOG_ITEM, BACKLOG_LOOSE, "BACKLOG.md")
    assert "P1-1" in problem and "line 1" in problem and "line 3" in problem


def test_a_repeated_backlog_id_fails_whatever_its_status_box():
    text = "- [x] P1-1 — done\n- [ ] P1-1 — open again\n"
    [problem] = id_problems(text, BACKLOG_ITEM, BACKLOG_LOOSE, "BACKLOG.md")
    assert "line 1" in problem and "line 2" in problem


def test_a_repeated_decision_id_fails_and_names_both_lines():
    text = "**D1 — Audio first.** text\n\n**D2 — Level.** text\n**D1 — Again.** text\n"
    [problem] = id_problems(text, DECISION_HEADING, DECISION_LOOSE, "DECISIONS.md")
    assert "D1" in problem and "line 1" in problem and "line 4" in problem


def test_an_id_in_prose_is_not_an_id():
    backlog = "- [ ] P1-1 — first\n  Depends on P1-1, which is P1-1.\nSee P1-1 — and P1-1 —.\n"
    assert id_problems(backlog, BACKLOG_ITEM, BACKLOG_LOOSE, "BACKLOG.md") == []
    decisions = "**D1 — Audio first.** as D1 says, and **D1** again\nSee D1 — and D1 —.\n"
    assert id_problems(decisions, DECISION_HEADING, DECISION_LOOSE, "DECISIONS.md") == []


def test_a_malformed_id_line_fails_and_is_never_skipped():
    for bad in ["- [?] P1-1 — odd box", "- [ ] P1-1 - hyphen not dash", "- [ ] P1 — no number", "  - [ ] P1-2 — indented",
                "- [ ]P1-3 — no space"]:
        problems = id_problems(bad + "\n", BACKLOG_ITEM, BACKLOG_LOOSE, "BACKLOG.md")
        assert len(problems) == 1 and "BACKLOG.md:1" in problems[0], bad
    for bad in ["**D1 - hyphen.** x", "**D 1 — space.** x", "**Decision — x**"]:
        problems = id_problems(bad + "\n", DECISION_HEADING, DECISION_LOOSE, "DECISIONS.md")
        assert len(problems) == 1 and "DECISIONS.md:1" in problems[0], bad
