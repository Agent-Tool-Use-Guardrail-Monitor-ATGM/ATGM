"""One scheduled cycle of reviewed-data training using the existing trainers."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone

SKIPPED = 75   # exit code: no fair comparison was possible (no champion or no fresh holdout); not a failure
STATUS = {0: "succeeded", SKIPPED: "skipped"}


def commands(models_dir, announce=False, b2_dir=None, b3_dir=None):
    """B1 runs its own gate; B2/B3 train candidates in <their registry>/candidates."""
    b2_dir, b3_dir = Path(b2_dir or models_dir), Path(b3_dir or models_dir)
    # Candidates must never share the live registry before a promotion gate.
    candidates = lambda registry: ["--source", "db", "--models-dir", str(registry / "candidates")]
    b1 = [sys.executable, str(Path(__file__).with_name("promote_b1.py")),
          "--source", "db", "--current-champion", "--dataset-dir", "/dataset",
          "--models-dir", str(models_dir), "--holdout-scenarios", "b4-holdout.jsonl", "--promote"]
    if announce:
        b1.append("--announce")
    return {
        "b1": b1,
        "b2": [sys.executable, "-m", "b2_classifier.main", *candidates(b2_dir)],
        **{f"b3-{agent}": [sys.executable, "-m", "b3_markov.main", *candidates(b3_dir),
                            "--agent", agent, "--normal-by", "label"]
           for agent in ("A", "B")},
    }


def run_cycle(models_dir, announce=False, runner=subprocess.run, b2_dir=None, b3_dir=None):
    registry = {"b2": Path(b2_dir or models_dir), "b3": Path(b3_dir or models_dir)}
    results = {}
    for name, command in commands(models_dir, announce, b2_dir, b3_dir).items():
        try:
            result = runner(command, timeout=3600, check=False)
            results[name] = result.returncode
            if result.returncode == 0 and name != "b1":
                holdout = os.getenv("B4_HOLDOUT_SCENARIOS")
                agent_a = os.getenv("B4_AGENT_A_HOLDOUT")
                if not holdout or (name == "b3-A" and not agent_a):
                    print(f"{name}: independent holdout not configured; candidate retained", flush=True)
                    results[name] = SKIPPED
                    continue
                promotion = [sys.executable, str(Path(__file__).with_name("promote_other.py")),
                             name, "--models-dir", str(registry[name[:2]]), "--dataset-dir", "/dataset",
                             "--holdout-scenarios", holdout]
                if name == "b3-A":
                    promotion.extend(["--agent-a-holdout", agent_a])
                if announce:
                    promotion.append("--announce")
                results[name] = runner(promotion, timeout=3600, check=False).returncode
        except (subprocess.TimeoutExpired, OSError):
            results[name] = 1
    return results


def publish_results(results, bootstrap, producer=None):
    """Publish job outcomes; these do not imply model promotion or accuracy."""
    if producer is None:
        from confluent_kafka import Producer
        producer = Producer({"bootstrap.servers": bootstrap})
    pending = []
    for name, code in results.items():
        event = {"schema_version": "1.0", "event_id": str(uuid.uuid4()),
                 "event_type": "retraining.completed", "occurred_at": datetime.now(timezone.utc).isoformat(),
                 "data": {"detector": "b4", "job": name, "exit_code": code,
                          "status": STATUS.get(code, "failed")}}
        producer.produce("stats", key=name, value=json.dumps(event),
                         on_delivery=lambda error, _: pending.append(error))
    remaining = producer.flush(10)
    if remaining or len(pending) != len(results) or any(error is not None for error in pending):
        raise RuntimeError("Kafka did not acknowledge all retraining outcomes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    env = os.environ.get
    parser.add_argument("--models-dir", type=Path, default=Path(env("B4_MODELS_DIR", "models")),
                        help="B1 registry (the volume b1-scorer reads)")
    parser.add_argument("--b2-models-dir", type=Path, default=env("B4_B2_MODELS_DIR"),
                        help="B2 registry (where b2-train saves); default: --models-dir")
    parser.add_argument("--b3-models-dir", type=Path, default=env("B4_B3_MODELS_DIR"),
                        help="B3 registry (where b3-train saves); default: --models-dir")
    parser.add_argument("--announce", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=0,
                        help="Repeat after each cycle; zero runs once")
    args = parser.parse_args()
    if args.interval_seconds < 0:
        parser.error("--interval-seconds must be nonnegative")
    if not os.getenv("ANALYTICS_DB"):
        parser.error("ANALYTICS_DB is required")
    while True:
        results = run_cycle(args.models_dir, args.announce,
                            b2_dir=args.b2_models_dir, b3_dir=args.b3_models_dir)
        print(json.dumps({"training_exit_codes": results}), flush=True)
        try:
            publish_results(results, os.getenv("KAFKA_BOOTSTRAP", "localhost:29092"))
        except Exception as exc:
            print(f"Retraining outcome publication failed: {type(exc).__name__}", file=sys.stderr, flush=True)
            results["telemetry"] = 1
        if not args.interval_seconds:
            return int(any(code not in STATUS for code in results.values()))
        time.sleep(args.interval_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
