import importlib.util
from pathlib import Path
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location("init_models", Path(__file__).parents[1] / "init_models.py")
init = importlib.util.module_from_spec(spec)
spec.loader.exec_module(init)


def registries(monkeypatch, tmp_path):
    for i in (1, 2, 3):
        monkeypatch.setenv(f"B{i}_MODELS_DIR", str(tmp_path / f"b{i}"))


def test_trains_only_missing_models(monkeypatch, tmp_path):
    registries(monkeypatch, tmp_path)
    existing = tmp_path / "b1" / "b1-binary" / "2026_random_forest"
    existing.mkdir(parents=True)
    (existing / "model.joblib").write_bytes(b"x")
    calls = []
    status = init.run(lambda command, **kw: calls.append(command) or SimpleNamespace(returncode=0))
    assert status == {"b1": "present", "b2": "trained", "b3-A": "trained", "b3-B": "trained"}
    assert [c[2] for c in calls] == ["b2_classifier.main", "b3_markov.main", "b3_markov.main"]
    assert all("--announce" in c for c in calls)


def test_b3_agents_are_checked_separately(monkeypatch, tmp_path):
    registries(monkeypatch, tmp_path)
    folder = tmp_path / "b3" / "b3-markov-chain" / "B" / "v1"
    folder.mkdir(parents=True)
    (folder / "transition_table.json").write_text("{}")
    status = init.run(lambda command, **kw: SimpleNamespace(returncode=0))
    assert status["b3-B"] == "present" and status["b3-A"] == "trained"


def test_failure_is_reported_and_others_still_run(monkeypatch, tmp_path):
    registries(monkeypatch, tmp_path)
    codes = iter([1, 0, 0, 0])
    status = init.run(lambda command, **kw: SimpleNamespace(returncode=next(codes)))
    assert status["b1"] == "failed (exit 1)" and status["b2"] == "trained"
    monkeypatch.setattr(init, "run", lambda: status)
    assert init.main() == 1
