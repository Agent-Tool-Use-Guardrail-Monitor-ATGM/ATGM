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


def commands(models_dir, announce=False):
    common = ["--source", "db", "--models-dir", str(models_dir)]
    publish = ["--announce"] if announce else []
    return {
        "b1": [sys.executable, "-m", "b1_classifier.main", *common, *publish],
        "b2": [sys.executable, "-m", "b2_classifier.main", *common, *publish],
        **{f"b3-{agent}": [sys.executable, "-m", "b3_markov.main", *common,
                            "--agent", agent, "--normal-by", "label", *publish]
           for agent in ("A", "B")},
    }


def run_cycle(models_dir, announce=False, runner=subprocess.run):
    results = {}
    for name, command in commands(models_dir, announce).items():
        try:
            result = runner(command, timeout=3600, check=False)
            results[name] = result.returncode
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
                          "status": "succeeded" if code == 0 else "failed"}}
        producer.produce("stats", key=name, value=json.dumps(event),
                         on_delivery=lambda error, _: pending.append(error))
    remaining = producer.flush(10)
    if remaining or len(pending) != len(results) or any(error is not None for error in pending):
        raise RuntimeError("Kafka did not acknowledge all retraining outcomes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models-dir", type=Path, default=Path("models"))
    parser.add_argument("--announce", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=0,
                        help="Repeat after each cycle; zero runs once")
    args = parser.parse_args()
    if args.interval_seconds < 0:
        parser.error("--interval-seconds must be nonnegative")
    if not os.getenv("ANALYTICS_DB"):
        parser.error("ANALYTICS_DB is required")
    while True:
        results = run_cycle(args.models_dir, args.announce)
        print(json.dumps({"training_exit_codes": results}), flush=True)
        try:
            publish_results(results, os.getenv("KAFKA_BOOTSTRAP", "localhost:29092"))
        except Exception as exc:
            print(f"Retraining outcome publication failed: {type(exc).__name__}", file=sys.stderr, flush=True)
            results["telemetry"] = 1
        if not args.interval_seconds:
            return int(any(results.values()))
        time.sleep(args.interval_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
