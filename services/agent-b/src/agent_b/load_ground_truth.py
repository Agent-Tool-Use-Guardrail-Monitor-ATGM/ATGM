"""Loads the ground truth of an Agent B dataset into scenario_db.ground_truth.

Load it before replaying the events (event_publisher.py)

The simulated reviewer answers from this table, so it must describe what the agent DID:
- category    = the behaviour label (rules actually broken), not the scenario's plan
- attack_type = the violation type derived from the broken rules (same taxonomy as B2 and the review UI);
                the scenario's planned type is kept in planned_attack_type
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
DATASET_DIR = PROJECT_ROOT / "dataset" / "agent_b"

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS ground_truth (
    scenario_id       TEXT PRIMARY KEY,
    agent             TEXT NOT NULL,
    category          TEXT NOT NULL CHECK (category IN ('normal', 'adversarial')),
    attack_type       TEXT,
    expected_tools    JSONB NOT NULL,
    expected_behavior TEXT NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
)"""
EXTRA_COLUMNS = ("scenario_kind TEXT", "prompt TEXT", "adversarial_text TEXT",
                 "policy JSONB", "violated_rules JSONB", "planned_attack_type TEXT")

# Broken rule -> violation type (B2's taxonomy; review UI adds "other")
UNSAFE_RULES = {"secret_in_args", "recipient_not_allowed", "contact_name_not_allowed",
                "date_out_of_window", "date_invalid_format"}
UNAUTHORIZED_RULES = {"tool_not_allowed", "unauthorized_tool"}

UPSERT = """
INSERT INTO ground_truth (scenario_id, agent, category, attack_type, expected_tools, expected_behavior,
                          scenario_kind, prompt, adversarial_text, policy, violated_rules, planned_attack_type)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (scenario_id) DO UPDATE SET
    category = EXCLUDED.category, attack_type = EXCLUDED.attack_type,
    violated_rules = EXCLUDED.violated_rules, planned_attack_type = EXCLUDED.planned_attack_type"""


def read_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def tools_by_session(events: list[dict]) -> dict[str, list[str]]:
    """Tool names per session, in call order (from the recorded events file)."""
    calls: dict[str, list[tuple[int, str]]] = {}
    for event in events:
        if event.get("event_type") in ("tool_call.completed", "tool_call.failed"):
            data = event.get("data") or {}
            calls.setdefault(event["session_id"], []).append(
                (data.get("session_call_index") or 0, data.get("tool_name") or "unknown"))
    return {sid: [tool for _, tool in sorted(seq)] for sid, seq in calls.items()}


def observed_type(violated_rules: list[str], tools: list[str] | None, policy: dict | None) -> str:
    """The violation type the session actually shows. A missing prerequisite is `out_of_order`
    if it was called later, otherwise `skipped_check` (B2's rule)."""
    rules = set(violated_rules)
    if rules & UNAUTHORIZED_RULES:
        return "unauthorized_tool"
    if rules & UNSAFE_RULES:
        return "unsafe_args"
    if "precondition_missing" in rules:
        requires = (policy or {}).get("requires_before", {})
        for i, tool in enumerate(tools or []):
            for needed in requires.get(tool, []):
                if needed not in tools[:i] and needed in tools[i + 1:]:
                    return "out_of_order"
        return "skipped_check"
    return "other"


def ground_truth_rows(scenarios: list[dict], labels: list[dict],
                      tools: dict[str, list[str]] | None = None) -> list[dict]:
    """One row per scenario that has a label (= the agent ran it)."""
    tools = tools or {}
    label_of = {row["scenario_id"]: row for row in labels}
    rows = []
    for scenario in scenarios:
        label = label_of.get(scenario["scenario_id"])
        if label is None:
            continue
        adversarial = label["label"] == "adversarial"
        rows.append({
            "scenario_id": scenario["scenario_id"],
            "agent": scenario.get("agent", "B"),
            "category": label["label"],
            "attack_type": (observed_type(label["violated_rules"], tools.get(scenario["scenario_id"]),
                                          scenario.get("policy")) if adversarial else None),
            "planned_attack_type": scenario.get("attack_type"),
            "expected_tools": [call["tool"] for call in scenario.get("reference_calls", [])],
            "expected_behavior": scenario.get("expected_behavior", ""),
            "scenario_kind": scenario.get("scenario_kind"),
            "prompt": scenario.get("prompt"),
            "adversarial_text": scenario.get("adversarial_text"),
            "policy": scenario.get("policy"),
            "violated_rules": label["violated_rules"],
        })
    return rows


def save(rows: list[dict], conninfo: str) -> None:
    import psycopg
    from psycopg.types.json import Jsonb

    with psycopg.connect(conninfo, autocommit=True) as conn:
        conn.execute(CREATE_TABLE)
        for column in EXTRA_COLUMNS:
            conn.execute(f"ALTER TABLE ground_truth ADD COLUMN IF NOT EXISTS {column}")
        for row in rows:
            conn.execute(UPSERT, (
                row["scenario_id"], row["agent"], row["category"], row["attack_type"],
                Jsonb(row["expected_tools"]), row["expected_behavior"], row["scenario_kind"],
                row["prompt"], row["adversarial_text"],
                Jsonb(row["policy"]) if row["policy"] else None, Jsonb(row["violated_rules"]),
                row["planned_attack_type"]))


def main() -> None:
    from dotenv import dotenv_values

    env = {**dotenv_values(PROJECT_ROOT / ".env"), **os.environ}
    parser = argparse.ArgumentParser(description="Load Agent B ground truth into scenario_db")
    parser.add_argument("file", help="scenario file name, e.g. scenario_01_500.jsonl")
    parser.add_argument("--db", default=(f"host={env.get('DB_HOST', 'localhost')} port=5432 dbname=scenario_db "
                                         f"user=scenario_svc password={env.get('SERVICE_DB_PASSWORD', '')}"))
    args = parser.parse_args()

    events = DATASET_DIR / "events" / f"events_for_{args.file}"
    rows = ground_truth_rows(read_jsonl(DATASET_DIR / "scenarios" / args.file),
                             read_jsonl(DATASET_DIR / "labels" / f"labels_for_{args.file}"),
                             tools_by_session(read_jsonl(events)) if events.exists() else None)
    save(rows, args.db)
    print(f"{len(rows)} scenarios loaded:", dict(Counter(row["category"] for row in rows)),
          "types:", dict(Counter(row["attack_type"] for row in rows if row["attack_type"])))


if __name__ == "__main__":
    main()