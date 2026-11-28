import importlib.util
from pathlib import Path
from types import SimpleNamespace
import subprocess
import pytest


spec = importlib.util.spec_from_file_location("retrain_all", Path(__file__).parents[1] / "retrain_all.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_all_trainers_use_reviewed_data_and_correct_agent():
    jobs = module.commands(Path("models"), True)
    assert set(jobs) == {"b1", "b2", "b3-A", "b3-B"}
    for cmd in jobs.values():
        assert cmd[cmd.index("--source") + 1] == "db"
    assert "--announce" in jobs["b1"] and "--promote" in jobs["b1"]
    assert all("--announce" not in jobs[job] for job in ("b2", "b3-A", "b3-B"))
    assert jobs["b2"][jobs["b2"].index("--models-dir") + 1].endswith("candidates")
    assert jobs["b3-A"][jobs["b3-A"].index("--agent") + 1] == "A"
    assert "--announce" not in module.commands(Path("models"))["b2"]


def test_failed_or_timed_out_trainer_does_not_skip_others(monkeypatch):
    monkeypatch.delenv("B4_HOLDOUT_SCENARIOS", raising=False)
    monkeypatch.delenv("B4_AGENT_A_HOLDOUT", raising=False)
    calls = []
    def runner(command, **kwargs):
        calls.append(command)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(command, 3600)
        return SimpleNamespace(returncode=2 if len(calls) == 2 else 0)
    assert module.run_cycle(Path("models"), runner=runner) == {
        "b1": 1, "b2": 2, "b3-A": module.SKIPPED, "b3-B": module.SKIPPED}


def test_scheduler_waits_between_cycles_and_keeps_failure_visible(monkeypatch, capsys):
    monkeypatch.setenv("ANALYTICS_DB", "test")
    monkeypatch.setattr(module.sys, "argv", ["retrain_all", "--interval-seconds", "3600"])
    monkeypatch.setattr(module, "run_cycle", lambda *args, **kwargs: {"b2": 1})
    monkeypatch.setattr(module, "publish_results", lambda *args: None)
    def stop(seconds):
        assert seconds == 3600
        raise KeyboardInterrupt
    monkeypatch.setattr(module.time, "sleep", stop)
    with pytest.raises(KeyboardInterrupt):
        module.main()
    assert '"b2": 1' in capsys.readouterr().out


def test_outcomes_publish_success_and_failure():
    import json
    class Producer:
        def __init__(self):
            self.events = []
        def produce(self, topic, key, value, on_delivery):
            self.events.append((topic, key, json.loads(value)))
            on_delivery(None, None)
        def flush(self, timeout):
            return 0
    producer = Producer()
    module.publish_results({"b2": 0, "b3-A": 1, "b3-B": module.SKIPPED}, "unused", producer)
    assert [event[2]["data"]["status"] for event in producer.events] == ["succeeded", "failed", "skipped"]
    assert all(event[0] == "stats" for event in producer.events)


def test_outcomes_fail_if_kafka_does_not_acknowledge():
    class Producer:
        def produce(self, *args, **kwargs):
            pass
        def flush(self, timeout):
            return 1
    with pytest.raises(RuntimeError):
        module.publish_results({"b1": 0}, "unused", Producer())


def test_each_model_uses_its_own_registry(monkeypatch):
    monkeypatch.setenv("B4_HOLDOUT_SCENARIOS", "b4-holdout.jsonl")
    monkeypatch.delenv("B4_AGENT_A_HOLDOUT", raising=False)
    jobs = module.commands(Path("/models"), b2_dir=Path("/models-b2"), b3_dir=Path("/models-b3"))
    assert jobs["b1"][jobs["b1"].index("--models-dir") + 1] == "/models"
    assert jobs["b2"][jobs["b2"].index("--models-dir") + 1] == "/models-b2/candidates"
    assert jobs["b3-B"][jobs["b3-B"].index("--models-dir") + 1] == "/models-b3/candidates"
    calls = []
    def runner(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0)
    results = module.run_cycle(Path("/models"), runner=runner, b2_dir=Path("/models-b2"), b3_dir=Path("/models-b3"))
    gates = {c[2]: c[c.index("--models-dir") + 1] for c in calls if c[1].endswith("promote_other.py")}
    assert gates == {"b2": "/models-b2", "b3-B": "/models-b3"}
    assert results["b3-A"] == module.SKIPPED


def test_skipped_does_not_fail_the_cycle(monkeypatch):
    monkeypatch.setenv("ANALYTICS_DB", "test")
    monkeypatch.setattr(module.sys, "argv", ["retrain_all"])
    monkeypatch.setattr(module, "run_cycle", lambda *args, **kwargs: {"b1": 0, "b3-A": module.SKIPPED})
    monkeypatch.setattr(module, "publish_results", lambda *args: None)
    assert module.main() == 0
