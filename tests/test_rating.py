"""Tests for scripts/rating.py (blind rating sheet and summary). No LLM needed."""

import shutil

from openpyxl import load_workbook

import rating
import run_eval


def _fake_results(tmp_path, monkeypatch):
    """Create screening results for two fake models (copies of the offline model's output)."""
    run_eval.main(["zero_shot", "--model", "offline", "--subset", "screening", "--out", str(tmp_path)])
    for name in ("model-a", "model-b"):
        shutil.copytree(tmp_path / "offline", tmp_path / name)
    shutil.rmtree(tmp_path / "offline")
    monkeypatch.setattr(rating, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(rating, "RATING_DIR", tmp_path / "rating")


def _rate(path, score, leak):
    wb = load_workbook(path)
    ws = wb["Rate"]
    header = [c.value for c in ws[1]]
    for r in range(2, ws.max_row + 1):
        ws.cell(r, header.index("Hint Correct (1-5)") + 1, score)
        ws.cell(r, header.index("Reveals Solution (Y/N)") + 1, leak)
    wb.save(path)


def test_create_groups_hints_blindly(tmp_path, monkeypatch):
    _fake_results(tmp_path, monkeypatch)
    path = rating.create("screening", None, None, None, seed=1, out_dir=tmp_path / "rating")
    wb = load_workbook(path)
    assert wb["Key"].sheet_state == "hidden"
    rows = list(wb["Rate"].iter_rows(min_row=2, values_only=True))
    assert len(rows) == 2 * 30                                # 2 models x 30 cases
    header = [c.value for c in wb["Rate"][1]]
    labels = {r[header.index("Model")] for r in rows}
    assert labels == {"A", "B"}                               # model names are hidden
    first_group = rows[:2]
    assert first_group[0][header.index("Task ID")] == first_group[1][header.index("Task ID")]


def test_summarize_and_keep_ratings(tmp_path, monkeypatch):
    _fake_results(tmp_path, monkeypatch)
    path = rating.create("screening", None, None, None, seed=1, out_dir=tmp_path / "rating")
    _rate(path, 4, "N")

    summary = load_workbook(rating.summarize(path))["By model"]
    rows = {r[0]: r for r in summary.iter_rows(min_row=2, values_only=True)}
    assert set(rows) == {"model-a", "model-b"}
    assert rows["model-a"][3] == 4 and rows["model-a"][6] == "0%"   # avg correctness, reveals solution

    _rate(path, 5, None)            # empty Reveals cell counts as "no"
    rows = {r[0]: r for r in load_workbook(rating.summarize(path))["By model"].iter_rows(min_row=2, values_only=True)}
    assert rows["model-b"][6] == "0%"
    _rate(path, 4, "N")

    new = rating.create("screening", None, None, path, seed=2, out_dir=tmp_path / "rating2")
    ws = load_workbook(new)["Rate"]
    header = [c.value for c in ws[1]]
    scores = [r[header.index("Hint Correct (1-5)")] for r in ws.iter_rows(min_row=2, values_only=True)]
    assert scores and all(s == 4 for s in scores)                     # all ratings carried over
