import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("promote_other", Path(__file__).parents[1] / "promote_other.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def test_independence_rejects_unknown_provenance_and_overlap():
    with pytest.raises(ValueError, match="provenance"):
        gate.independent(["h"], ["c"], {})
    with pytest.raises(ValueError, match="overlaps"):
        gate.independent(["h"], ["h"], {"training_session_ids": ["old"]})
    with pytest.raises(ValueError, match="overlaps"):
        gate.independent(["h"], ["c"], {"training_session_ids": ["h"]})
    gate.independent(["h"], ["c"], {"training_session_ids": ["old"]})


def test_b2_compares_same_holdout():
    class Model:
        def __init__(self, prediction):
            self.prediction = prediction
        def predict(self, x):
            return self.prediction
    calls = [{"tool_name": "find_contact", "session_call_index": 1}]
    rows = [("a", calls, []), ("b", calls, ["unsafe_args", "skipped_check", "out_of_order"])]
    old, new = gate.b2_scores(Model([[0, 0, 0], [0, 0, 0]]), Model([[0, 0, 0], [1, 1, 1]]), rows)
    assert new > old


def test_no_fair_comparison_is_reported_as_skipped(monkeypatch, capsys):
    def compare():
        raise ValueError("existing champion and staged candidate are required")
    monkeypatch.setattr(gate, "compare", compare)
    assert gate.main() == gate.SKIPPED
    assert '"status": "skipped"' in capsys.readouterr().out
