"""The seam of the repair of the engine's own failure with the settings; the rules are in `tests/findings/test_repair.py`."""
from types import SimpleNamespace

from vataga.engine import daemon, findings


def settings_that(repairs, *, looks_into_findings):
    def workflow_of(loaded, repository):
        if not looks_into_findings:
            raise ValueError(f"{repository} runs no workflow for findings")

    return SimpleNamespace(value=lambda key: repairs), workflow_of


def said(monkeypatch, repository, **options):
    loaded, workflow_of = settings_that("acme/engine", **options)
    monkeypatch.setattr(findings, "workflow_of", workflow_of)
    lines = []
    daemon.report_unrepairable(loaded, repository, lines.append)
    return lines


def test_a_repository_for_repairs_that_looks_into_no_finding_is_named_at_the_load(monkeypatch):
    [line] = said(monkeypatch, "acme/engine", looks_into_findings=False)

    assert "repairs.repository" in line and "acme/engine" in line


def test_nothing_is_said_of_a_repository_that_can_take_the_finding_or_is_not_for_repairs(monkeypatch):
    assert said(monkeypatch, "acme/engine", looks_into_findings=True) == []
    assert said(monkeypatch, "acme/other", looks_into_findings=False) == []
