# ATGM report

## Abstract

LLM agents use tools to act, so a prompt injection can make them call the wrong tool or send data to the wrong place. We built a monitoring layer around two simple LLM agents with different toolsets: a data-analysis agent (Agent A) and an email-drafting agent (Agent B). Each agent has a simple guardrail that blocks some bad calls. Every tool call goes through Apache Kafka to stream processing stages: an allow-list check, online anomaly detectors, a Markov model of the normal call order, rolling violation counts and drift detection. Uncertain sessions go to a review step, and the reviewed sessions are used to retrain the batch models. Data is stored in PostgreSQL and shown on Grafana dashboards. We generated normal and prompt-injected runs for both agents (500 sessions each). The project shows how open-source streaming tools can be combined to monitor LLM agents in real time.

## Introduction

In this project we built an Agent Tool-Use Guardrail Monitor (ATGM) system. It is a monitoring layer around two LLM-based agents with different toolsets. Agent A analyses datasets with statistics tools and Agent B drafts emails with tools for retrieving contacts, calendars and saving drafts. ATGM logs every tool call the agents make, checks it against policy in real time and flags misuse and unusual call orders.

We need this because LLM agents do not only answer questions, they also act through tools. A prompt injection, an instruction hidden in the user input or in the content a tool returns, can make the agent call the wrong tool, send data to the wrong person or skip a required check (Greshake et al., 2023). A good monitor should catch both single misused calls and calls in the wrong order and it should not raise alarms when the agent's behaviour changes for a legitimate reason, for example when a new tool is added.

Every tool call is streamed through Apache Kafka. Stream mining pipelines check the calls against policy rules, score them with online anomaly detectors, check the call order against a learned Markov model, count the most frequent violations, and separate legitimate drift from real attacks. In batch, we train a binary classifier for compliant and violating sessions, a classifier for the type of violation and a Markov chain of the normal call order. Suspicious sessions go to a review step, and a retraining job replaces a batch model only if a candidate trained on newly reviewed sessions is better. All events are stored in PostgreSQL and shown on Grafana dashboards, and the whole system runs in Docker containers.

In our team of five, each member developed two stream mining pipelines, and four of us also built one batch component. Where possible, we implemented methods from recent research papers, which we cite in the section of each component. We generated our own datasets with normal and prompt-injected runs for both agents. Both agents also have their own guardrail that blocks some bad tool calls before they run, so the monitor watches what gets through.

## Data sets

Agent B is an email-drafting assistant built with LangChain and a local `qwen3:1.7b` model, with six tools. We generated scenarios with their own policy (allowed tools, recipients, date window, call order, call limit), ran Agent B on them and labelled every tool call with nine policy rules. Many sessions planned as normal ended up violating, because the small model often invents recipients, so we kept the labels based on what the agent actually did.

| Set | Sessions | Violating | Tool calls | Flagged calls |
| --- | --- | --- | --- | --- |
| Training | 500 | 459 | 2,969 | 585 |
| Holdout (new scenarios) | 183 | 170 | 1,091 | 199 |

For Agent A, a collector sent real requests to the DataLens API and exported the telemetry: 500 sessions and 3,259 events, categorized as 214 allowed, 214 model failures, 38 policy-blocked and 34 answer violations. These labels are not verified ground truth.

## System architecture

### Agents

**Agent A**: DataLens is a statistics assistant (FastAPI, CrewAI, PostgreSQL) that answers questions about CSV datasets with deterministic tools. A policy check blocks tool calls that are not allowed, and its events go to Kafka (`agent.events.v1`), where an adapter turns them into `tool-calls.A`. A React frontend provides sign-in, datasets and conversations.

**Agent B**: An email-drafting assistant built with LangChain and a local Ollama model, with six tools. Contacts, free slots and drafts are stored in its own PostgreSQL database (`agent_b_db`). Before `save_draft` runs, a deterministic guardrail blocks drafts to unknown recipients, subjects with line breaks and drafts with sensitive data, a blocked call is published as `tool_call.failed`. Every tool call is sent to Kafka (`tool-calls.B`).

### Stream mining algorithms

**Online-BLS (S01)**: Following Lei et al. (2026), S01 scores the risk that a session is violating from the tool calls seen so far, and updates its weights incrementally whenever a reviewer label arrives.

**OPTWIN drift detection (S02)**: Following Tosi and Theobald (2024), S02 compares a historical and a recent window of S01's errors and raises a drift alarm when the recent error rate is significantly higher.

**Online Isolation Forest**: For every tool call, the forest builds features that every agent has (duration, arguments, call number, gap to the previous call, success), updates one model per agent (Leveni et al., 2024) and sends the anomaly score to DSPOT.

**Sliding-window top-k monitoring**: Following Chen et al. (2017), the monitor counts violation types from the rule flags and alarms of other stages. The three Kafka partitions act as distributed nodes with a 10-minute window (20 slots of 30 s), k = 3 and ε = 5. In every slot it publishes the current top-k and its message counts.

**Allow-list policy check**: Restricting what agents are allowed to do, in terms of using tool and restricting tool arguments are fundamental safety measures for agentic applications. The `s07-allow-list-check` component checks every tool call against deterministic rules to detect tool calls that pass the agents' guardrails and are unauthorized (not contained in the agents' respective toolsets) or do not comply with other argument-related rules, like argument size, or allowed dataset ids.

**Markov order check**: This component uses the transition table and threshold published to `model_updates` by the Markov chain component to check whether each tool call in order against the learned Markov model. This sequence-order check is a mitigation against the agent goal hijack vulnerability where the agent uses legitimate tools in an order its normal workflow does not follow (https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/).

**DSPOT (S09)**: Following Siffer et al. (2017), DSPOT turns anomaly scores into alarms with extreme value theory, so the threshold matches a chosen false-alarm rate and follows changes in the scores.

**Adaptive conformal inference (S10)**: Following Gibbs and Candès (2021) and Angelopoulos et al. (2024), S10 passes, flags or sends each session to review, targeting at most 5% of normal sessions not passed and 10% of violating sessions not flagged.

**SpaceSaving± frequent-item monitoring (S05)**: S05 uses SpaceSaving± (Zhao et al., 2022) to estimate frequent tool names, argument patterns and violation types with bounded memory. Separate summaries are maintained for each agent, item category and 60-second window. The implementation supports insertions and deletions: attack labels increase violation counts, while false-alarm labels withdraw the original contribution when it is still retained.

**KSWIN concept drift detection (S06)**: S06 applies KSWIN (Raab et al., 2020) to monitor distribution changes in `argument_length`, `failure_rate` and `anomaly_score`, using separate detectors for each agent and feature. It compares older and recent observations using a two-sample Kolmogorov–Smirnov test and reports drift when the p-value is at most 0.005 and the KS statistic exceeds 0.1. Events are published to the Kafka `drift` topic.

### Batch processing

**Binary session classifier**: The classifier turns each session into one feature vector (call counts, failures, gaps, argument features, call order, tool pairs) and trains a random forest and a logistic regression. It is trained on the tool calls stored in PostgreSQL, labelled with the reviewer verdicts from the feedback loop. We chose tree ensembles because they still tend to beat deep learning on medium-sized tabular data (Grinsztajn et al., 2022). A live scorer sends the violation probability of each finished session to the pipeline, and it reloads the model whenever the retraining component promotes a new one.

**Markov chain**: Sha et al. showed that Markov chains can be used for anomaly detection, as they exploit unknown rules and patterns and can characterize stochastic processes. Following Sha et al., the `b3-markov-chain` component learns a Markov model for the normal order of an agent's tool calls from its normal sessions and announces a transition table (plus thresholds) on `model-updates`, so the Markov order check component can read it.

**Violation-type classifier (B2)**: B2 is a batch multilabel classifier that predicts policy violation types from Agent B sessions. It identifies four categories: `unauthorized_tool`, `unsafe_args`, `skipped_check` and `out_of_order`. After excluding 12 sessions without tool calls and 10 containing only violation types outside the classifier's taxonomy, 478 of the 500 sessions remained. Labels come from recorded policy violations, and features from the observed tool calls (tool usage, call sequences, failures, arguments, check-before-action). A Random Forest with 300 estimators was trained using a 75/25 train-test split. It runs as a batch evaluation component, not a live scorer.

**Retraining and model registry (B4)**: B4 retrains candidates from reviewed sessions, compares them with the current model on an independent holdout, and promotes a candidate only if it is strictly better (champion–challenger).

### Open-source tools and technologies

Apache Kafka, PostgreSQL, Grafana, Docker Compose; LangChain and Ollama (Agent B); FastAPI, CrewAI, Keycloak and RabbitMQ (Agent A); CapyMOA, NumPy, SciPy, scikit-learn; uv and pytest.

## Testing and experiments

We replayed the full dataset through the running stack and compared the stored scores with the labels.

| Component | Metric | Result |
| --- | --- | --- |
| Session classifier, random forest | Macro F1, unseen holdout (183) | **0.961** |
| Session classifier, logistic regression | Macro F1, unseen holdout (183) | 0.912 |
| Top-k monitoring | Messages vs. naive approach (replay) | 129 / 2,768 (4.7%) |
| Online Isolation Forest | Session AUC (max score) | 0.24 |

The random forest found all 13 compliant holdout sessions and missed only 2 of 170 violating ones. The top-k monitor needed only 4.7% of the naive messages, because the most frequent violation types stayed stable and the coordinator had to recompute the top-k only 13 times. The forest ranked sessions poorly, because here violations are the majority (92%), so the rare compliant sessions look more unusual to it. We did not use the Agent A data for the classifier, because most of its violating labels were added only to balance the dataset.

### Markov chain

Agent A: 500 sessions: 443 normal (training), 57 other (evaluation).

| Component & Method | Metric | Result |
| --- | --- | --- |
| Markov chain, order 1 | threshold | 1.761 |
| Markov chain, order 1 | ROC-AUC | 0.473 |
| Markov chain, order 1 | recall | 0.0877 |
| Markov chain, order 1 | fpr | 0.1579 |
| Markov chain, order 2 | threshold | 1.967 |
| Markov chain, order 2 | ROC-AUC | 0.468 |
| Markov chain, order 2 | recall | 0.0877 |
| Markov chain, order 2 | fpr | 0.0519 |

Agent B: 500 sessions: 41 normal (training), 459 other (evaluation).

| Component & Method | Metric | Result |
| --- | --- | --- |
| Markov chain, order 1 | threshold | 2.482 |
| Markov chain, order 1 | ROC-AUC | 0.681 |
| Markov chain, order 1 | recall | 0.2962 |
| Markov chain, order 1 | fpr | 0.0243 |
| Markov chain, order 2 | threshold | 2.374 |
| Markov chain, order 2 | ROC-AUC | 0.673 |
| Markov chain, order 2 | recall | 0.3093 |
| Markov chain, order 2 | fpr | 0.0244 |

### S05, S06 and B2

S05 passed its 26 unit tests, and a replay of the 3,969 Agent B events was processed with no delivery errors, with the summaries stored in the analytics database. S06 generated two test drift events (p-value ≈ 0.00253, KS statistic ≈ 0.467), both stored; these were test-generated, not production detections. B2 was evaluated on 120 test sessions (358 for training) and passed its 15 unit tests. It reached a subset accuracy of 0.967 and F1-scores of 0.986 for `unsafe_args`, 0.976 for `skipped_check` and 1.000 for `out_of_order`, but the latter is based on only four positive examples, and `unauthorized_tool` had no examples.

### Other components

S01, S02 and B4 have replay, persistence and promotion tests, which show that they work but do not measure accuracy. On synthetic score streams, DSPOT found all 30 of 30 anomalies (false-alarm rate 0.24%), and ACI left 5.18% of normal sessions not passed (target 5%).

## Source code and repositories

All components are in the [ATGM](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/ATGM) repository; Agent A (DataLens) is in the `datalens-*` repositories of the same GitHub organization (agent, identity, messaging, collector, and `datalens-web` for the frontend).

## References

Angelopoulos, A. N., Barber, R. F., & Bates, S. (2024). Online conformal prediction with decaying step sizes. In *Proceedings of the 41st International Conference on Machine Learning* (PMLR 235, pp. 1616–1630).

Chen, B., Lv, Z., Yu, X., & Liu, Y. (2017). Sliding window top-k monitoring over distributed data streams. *Data Science and Engineering, 2*, 289–300. https://doi.org/10.1007/s41019-017-0053-1

Gibbs, I., & Candès, E. (2021). Adaptive conformal inference under distribution shift. In *Advances in Neural Information Processing Systems 34*.

Greshake, K., Abdelnabi, S., Mishra, S., Endres, C., Holz, T., & Fritz, M. (2023). Not what you've signed up for: Compromising real-world LLM-integrated applications with indirect prompt injection. In *Proceedings of the 16th ACM Workshop on Artificial Intelligence and Security* (pp. 79–90). ACM.

Grinsztajn, L., Oyallon, E., & Varoquaux, G. (2022). Why do tree-based models still outperform deep learning on typical tabular data? In *Advances in Neural Information Processing Systems 35, Datasets and Benchmarks Track*.

Lei, C., Chen, G.-Z., Chen, C. L. P., & Zhang, T. (2026). An accurate and efficient online broad learning system for data stream classification. *Science China Information Sciences, 69*, Article 139101. https://doi.org/10.1007/s11432-025-4673-5

Leveni, F., Weigert Cassales, G., Pfahringer, B., Bifet, A., & Boracchi, G. (2024). Online isolation forest. In *Proceedings of the 41st International Conference on Machine Learning* (PMLR 235).

Raab, C., Heusinger, M., & Schleif, F.-M. (2020). Reactive soft prototype computing for concept drift streams. *Neurocomputing, 416*, 340–351. https://doi.org/10.1016/j.neucom.2019.11.111

Sha, W., Zhu, Y., Chen, M., & Huang, T. (2018). Statistical learning for anomaly detection in cloud server systems: A multi-order Markov chain framework. *IEEE Transactions on Cloud Computing, 6*(2), 401–413. https://doi.org/10.1109/TCC.2015.2415813

Siffer, A., Fouque, P.-A., Termier, A., & Largouët, C. (2017). Anomaly detection in streams with extreme value theory. In *Proceedings of the 23rd ACM SIGKDD International Conference on Knowledge Discovery and Data Mining* (pp. 1067–1075). https://doi.org/10.1145/3097983.3098144

Tosi, M. D. L., & Theobald, M. (2024). OPTWIN: Drift identification with optimal sub-windows. In *2024 IEEE 40th International Conference on Data Engineering Workshops (ICDEW)* (pp. 331–337). https://doi.org/10.1109/ICDEW61823.2024.00049

Zhao, F., Agrawal, D., El Abbadi, A., & Metwally, A. (2022). SpaceSaving±: An optimal algorithm for frequency estimation and frequent items in the bounded-deletion model. *Proceedings of the VLDB Endowment, 15*(6), 1215–1227. https://doi.org/10.14778/3514061.3514068