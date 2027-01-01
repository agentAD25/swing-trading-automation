"""Offline checks for the guarded revision-0005 candidate. No database socket."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, cast

import pytest

import migrations.env as env

ROOT = Path(__file__).resolve().parents[2]
CANDIDATE = ROOT / "docs" / "lane1" / "0005_trade_completion_approval.py"
STUB = ROOT / "docs" / "lane4a" / "proposed" / "0005_trade_completion_approval.py"


def _load(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_0005_is_not_on_the_alembic_versions_chain() -> None:
    names = {path.name for path in (ROOT / "migrations" / "versions").glob("*.py")}
    assert "0005_trade_completion_approval.py" not in names
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    pairs = cast(
        list[tuple[str, str | None]],
        [(rev.revision, rev.down_revision) for rev in script.walk_revisions()],
    )
    assert env.validate_revision_transition(None, "head", pairs) == env.ALLOWED_REVISIONS[-1]
    with pytest.raises(env.AlembicTargetRejected) as caught:
        env.validate_revision_transition(
            env.EXPLICIT_RECEIPT_REVISION, "0005_trade_completion_approval", pairs
        )
    assert caught.value.code == "unsupported_revision"


def test_review_stub_and_candidate_refuse_without_disposable_gate() -> None:
    stub = _load(STUB, "stub_0005")
    candidate = _load(CANDIDATE, "candidate_0005")
    with pytest.raises(RuntimeError, match="PROPOSED_REVISION_NOT_AUTHORIZED"):
        stub.upgrade()
    with pytest.raises(RuntimeError, match="PROPOSED_REVISION_NOT_AUTHORIZED"):
        candidate.upgrade()
    with pytest.raises(RuntimeError, match="PROPOSED_REVISION_NOT_AUTHORIZED"):
        stub.downgrade()
    with pytest.raises(RuntimeError, match="PROPOSED_REVISION_NOT_AUTHORIZED"):
        candidate.downgrade()


def test_candidate_binds_v6_schema_and_0004_predecessor() -> None:
    candidate = _load(CANDIDATE, "candidate_0005_meta")
    assert candidate.revision == "0005_trade_completion_approval"
    assert candidate.down_revision == "0004_instruction_receipts"
    sql = Path(candidate.SCHEMA_SQL).read_text(encoding="utf-8")
    assert "lane4a_native_oco_evidence" in sql
    assert "lane4a_broker_position_observations" in sql
    assert "lane4a_protected_lifecycles" in sql
    assert "DROP TABLE" not in sql
