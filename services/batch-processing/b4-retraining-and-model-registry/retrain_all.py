"""One scheduled cycle of reviewed-data training using the existing trainers."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time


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
        if not args.interval_seconds:
            return int(any(results.values()))
        time.sleep(args.interval_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
