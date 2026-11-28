# models-init

One-shot start-up job (like `kafka-init`): trains every batch model whose volume is still empty, from the
dataset files in the repository, announces it on `model-updates`, and exits. Existing models are left alone,
so only a fresh deployment (new machine, or `docker compose down -v`) trains; that takes about a minute.

| Model | Volume | Used live by |
|---|---|---|
| B1 | `b1-models` | b1-scorer |
| B2 | `b2-models` | (no live consumer yet) |
| B3 (A, B) | `b3-models` | S08, via `model-updates` |

To retrain on purpose, use the `b*-train` jobs or B4. To force a fresh start: `docker compose down -v`.
