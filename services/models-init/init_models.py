"""models-init: on start-up, train every batch model whose registry is still empty, then exit.

Runs once with `docker compose up -d` (like kafka-init). A model that already exists is left alone, so a
normal restart costs a second; only a fresh deployment (new machine, or `docker compose down -v`) trains.
Training uses the dataset files in the repository and the same arguments as the b*-train jobs, and
announces each new model on `model-updates`, so b1-scorer and S08 pick it up without a restart.

Environment: B1_MODELS_DIR [/models-b1]  B2_MODELS_DIR [/models-b2]  B3_MODELS_DIR [/models-b3]
             DATASET_DIR [/dataset]  AGENT_A_FILE [/dataset-a/all-events.jsonl]  KAFKA_BOOTSTRAP
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

env = os.environ.get


def jobs() -> list[tuple[str, Path, str, list[str]]]:
    """(name, registry, glob that matches a saved model, training command)"""
    b1, b2, b3 = (Path(env(f"B{i}_MODELS_DIR", f"/models-b{i}")) for i in (1, 2, 3))
    data, agent_a = env("DATASET_DIR", "/dataset"), env("AGENT_A_FILE", "/dataset-a/all-events.jsonl")
    py = sys.executable
    return [
        ("b1", b1, "b1-binary/*_random_forest/model.joblib",
         [py, "-m", "b1_classifier.main", "--source", "dataset", "--dataset-dir", data,
          "--scenarios", "scenario_01_500.jsonl", "--model", "random_forest", "--models-dir", str(b1), "--announce"]),
        ("b2", b2, "b2-violation-type/*/model.joblib",
         [py, "-m", "b2_classifier.main", "--dataset-dir", data, "--scenario-file", "scenario_01_500.jsonl",
          "--model", "random_forest", "--models-dir", str(b2), "--announce"]),
        ("b3-A", b3, "b3-markov-chain/A/*/transition_table.json",
         [py, "-m", "b3_markov.main", "--agent", "A", "--dataset-file", agent_a,
          "--exclude-labels", "model_failure", "--models-dir", str(b3), "--announce"]),
        ("b3-B", b3, "b3-markov-chain/B/*/transition_table.json",
         [py, "-m", "b3_markov.main", "--source", "dataset", "--dataset-dir", data,
          "--scenarios", "scenario_01_500.jsonl", "--smoothing", "additive", "--orders", "1", "2",
          "--models-dir", str(b3), "--announce"]),
    ]


def run(runner=subprocess.run) -> dict[str, str]:
    status = {}
    for name, registry, pattern, command in jobs():
        if any(registry.glob(pattern)):
            status[name] = "present"
            continue
        print(f"models-init: no {name} model in {registry}, training it", flush=True)
        result = runner(command, check=False, stdout=subprocess.DEVNULL)
        status[name] = "trained" if result.returncode == 0 else f"failed (exit {result.returncode})"
    return status


def main() -> int:
    status = run()
    print("models-init: " + ", ".join(f"{name} {state}" for name, state in status.items()), flush=True)
    return int(any(state.startswith("failed") for state in status.values()))


if __name__ == "__main__":
    sys.exit(main())
