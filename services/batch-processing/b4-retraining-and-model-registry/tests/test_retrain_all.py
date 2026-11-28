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
        assert "--announce" in cmd
    assert jobs["b3-A"][jobs["b3-A"].index("--agent") + 1] == "A"
    assert "--announce" not in module.commands(Path("models"))["b2"]


def test_failed_or_timed_out_trainer_does_not_skip_others():
    calls = []
    def runner(command, **kwargs):
        calls.append(command)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(command, 3600)
        return SimpleNamespace(returncode=2 if len(calls) == 2 else 0)
    assert module.run_cycle(Path("models"), runner=runner) == {
        "b1": 1, "b2": 2, "b3-A": 0, "b3-B": 0}


def test_scheduler_waits_between_cycles_and_keeps_failure_visible(monkeypatch, capsys):
    monkeypatch.setenv("ANALYTICS_DB", "test")
    monkeypatch.setattr(module.sys, "argv", ["retrain_all", "--interval-seconds", "3600"])
    monkeypatch.setattr(module, "run_cycle", lambda *args: {"b2": 1})
    def stop(seconds):
        assert seconds == 3600
        raise KeyboardInterrupt
    monkeypatch.setattr(module.time, "sleep", stop)
    with pytest.raises(KeyboardInterrupt):
        module.main()
    assert '"b2": 1' in capsys.readouterr().out
