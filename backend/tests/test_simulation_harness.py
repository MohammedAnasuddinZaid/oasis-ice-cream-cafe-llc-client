"""Run the reusable conversation harness as part of the normal test gate."""

from __future__ import annotations

from pathlib import Path

from backend.qa import simulation


def test_fast_conversation_simulation_subset(tmp_path: Path) -> None:
    summary = simulation.run(
        outdir=tmp_path / "simulations",
        tags={"fast"},
        quiet=True,
    )
    failed = [item["scenario"] for item in summary["scenarios"] if not item["ok"]]
    assert summary["failed"] == 0, failed
    assert summary["total"] >= 8
    assert (tmp_path / "simulations" / "results.json").exists()
    assert (tmp_path / "simulations" / "summary.txt").exists()
