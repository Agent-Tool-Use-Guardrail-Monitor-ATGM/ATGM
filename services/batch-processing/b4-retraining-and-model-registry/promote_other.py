"""Compare staged B2/B3 models on an independent, explicitly supplied holdout."""

import argparse
import json
import os
import sys
from pathlib import Path

from sklearn.metrics import f1_score, roc_auc_score


def independent(holdout_ids, training_ids, champion_metrics):
    if not holdout_ids or len(holdout_ids) != len(set(holdout_ids)):
        raise ValueError("holdout must contain unique sessions")
    previous = champion_metrics.get("training_session_ids")
    if not isinstance(previous, list) or not previous:
        raise ValueError("champion training provenance is missing")
    if set(holdout_ids) & (set(training_ids) | set(previous) |
                           set(champion_metrics.get("holdout_session_ids", []))):
        raise ValueError("holdout overlaps training or previous evaluation")


def b2_scores(champion, candidate, holdout):
    from b2_classifier.adapters.dataset import TRAINABLE_CLASSES
    from b2_classifier.domain.features import session_features

    labels = [[int(label in targets) for label in TRAINABLE_CLASSES] for _, _, targets in holdout]
    if not labels or any(len({row[i] for row in labels}) != 2 for i in range(len(TRAINABLE_CLASSES))):
        raise ValueError("holdout needs positive and negative examples for each B2 class")
    x = [session_features(calls) for _, calls, _ in holdout]
    return tuple(float(f1_score(labels, model.predict(x), average="macro", zero_division=0))
                 for model in (champion, candidate))


def b3_scores(champion_table, candidate_table, holdout):
    from b3_markov.domain.training import from_table

    labels = [int(s.label == "violating") for s in holdout]
    if set(labels) != {0, 1} or any(s.label not in {"compliant", "violating"} for s in holdout):
        raise ValueError("B3 holdout needs verified compliant and violating sessions")
    scores = []
    for table in (champion_table, candidate_table):
        detector = from_table(table)
        order = int(table["calibration"]["primary_order"])
        scores.append(float(roc_auc_score(labels, [detector.score(order, s)["score"] for s in holdout])))
    return tuple(scores)


SKIPPED = 75   # same code as retrain_all.SKIPPED


def main():
    try:
        return compare()
    except ValueError as exc:
        # No fair comparison is possible (no champion yet, missing provenance, or a holdout that was
        # already used): keep the candidate, keep the champion, and report "skipped" rather than "failed".
        print(json.dumps({"status": "skipped", "reason": str(exc)}), flush=True)
        return SKIPPED


def compare():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=["b2", "b3-A", "b3-B"])
    parser.add_argument("--models-dir", type=Path, required=True)
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--holdout-scenarios", required=True)
    parser.add_argument("--agent-a-holdout", type=Path)
    parser.add_argument("--announce", action="store_true")
    args = parser.parse_args()
    db = os.environ["ANALYTICS_DB"]
    models, candidates = args.models_dir, args.models_dir / "candidates"
    if args.model == "b2":
        from b2_classifier.adapters import dataset, model_store as store
        champion, candidate = store.latest(models), store.latest(candidates)
        holdout = dataset.from_files(args.dataset_dir, args.holdout_scenarios)
        holdout_ids = [str(row[0]) for row in holdout]
    else:
        from b3_markov.adapters import dataset, model_store as store
        agent = args.model[-1]
        champion, candidate = store.latest(models, agent), store.latest(candidates, agent)
        if agent == "A":
            if not args.agent_a_holdout:
                parser.error("B3 Agent A requires --agent-a-holdout")
            holdout = dataset.from_agent_a_file(args.agent_a_holdout)
            holdout = [s for s in holdout if s.label in {"compliant", "violating"}]
        else:
            holdout = dataset.from_dataset(args.dataset_dir, args.holdout_scenarios)
        holdout_ids = [str(s.session_id) for s in holdout]
    if champion is None or candidate is None:
        raise ValueError("existing champion and staged candidate are required")
    champion_metrics = json.loads((champion / "metrics.json").read_text(encoding="utf-8"))
    candidate_metrics = json.loads((candidate / "metrics.json").read_text(encoding="utf-8"))
    training_ids = candidate_metrics.get("training_session_ids")
    if not isinstance(training_ids, list) or not training_ids:
        raise ValueError("candidate training provenance is missing")
    independent(holdout_ids, training_ids, champion_metrics)
    incumbent, challenger = (b2_scores(store.load(champion), store.load(candidate), holdout)
                             if args.model == "b2" else
                             b3_scores(store.load(champion), store.load(candidate), holdout))
    report = {"model": args.model, "champion": champion.name, "candidate": candidate.name,
              "champion_score": incumbent, "challenger_score": challenger,
              "metric": "macro_f1" if args.model == "b2" else "roc_auc",
              "eligible_for_promotion": challenger > incumbent,
              "training_session_ids": training_ids, "holdout_session_ids": holdout_ids}
    if report["eligible_for_promotion"]:
        if args.model == "b2":
            folder = store.save(store.load(candidate), {**report, "model": "random_forest"}, models)
            if args.announce:
                store.announce(folder, report, os.environ.get("KAFKA_BOOTSTRAP", "localhost:29092"))
        else:
            table = store.load(candidate)
            folder = store.save(table, report, models, store.version_name("additive"), agent)
            if args.announce:
                store.announce(folder, report, table, os.environ.get("KAFKA_BOOTSTRAP", "localhost:29092"), agent)
        report["saved_to"] = str(folder)
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
