# ATGM report 

## Abstract

TODO: Structured abstract (up to 200 words). Background, goal, method, results, impact.

## Introduction

In this project we built an Agent Tool-Use Guardrail Monitor (ATGM) system. It is a monitoring layer around two LLM-based agents with different toolsets. Agent A analyses datasets with statistics tools and Agent B drafts emails with tools for retrieveing contacts, calendars and saving drafts. ATGM logs every tool call the agents make, checks it against policy in real time and flags misuse and unusual call orders.

We need this because LLM agents do not only answer questions, they also act through tools. A prompt injection, an instruction hidden in the user input or in the content a tool returns, can make the agent call the wrong tool, send data to the wrong person or skip a required check (Greshake et al., 2023). A good monitor should catch both single misused calls and calls in the wrong order and it should not raise alarms when the agent's behaviour changes for a legitimate reason, for example when a new tool is added.

Every tool call is streamed through Apache Kafka. Stream mining pipelines check the calls against policy rules, score them with online anomaly detectors, check the call order against a learned Markov model, count the most frequent violations, and separate legitimate drift from real attacks. In batch, we train a binary classifier for compliant and violating sessions, a classifier for the type of violation and a Markov chain of the normal call order. Suspicious sessions go to a review step and a scheduled retraining job trains B1–B3 candidates from newly reviewed sessions in PostgreSQL. Each existing model is replaced only if an independent evaluation demonstrates improvement; unsuitable holdouts or missing provenance prevent promotion. All events are stored in PostgreSQL and shown on Grafana dashboards, and the whole system runs in Docker containers.

In our team of five, each member developed two stream mining pipelines, and four of us also built one batch component. Where possible, we implemented methods from recent research papers, which we cite in the section of each component. We generated our own datasets with normal and prompt-injected runs for both agents.
Both agents also have their own guardrail that blocks some bad tool calls before they run, so the monitor watches what gets through.

## Data sets

Agent B is an email-drafting assistant built with LangChain and a local `qwen3:1.7b` model, with six tools. We generated scenarios with their own policy (allowed tools, recipients, date window, call order, call limit), ran Agent B on them and labelled every tool call with nine policy rules. Many sessions planned as normal ended up violating, because the small model often invents recipients, so we kept the labels based on what the agent actually did.

| Set | Sessions | Violating | Tool calls | Flagged calls |
| --- | --- | --- | --- | --- |
| Training | 500 | 459 | 2,969 | 585 |
| Holdout (new scenarios) | 183 | 170 | 1,091 | 199 |

### Agent A dataset and collection (Maksim)

DataLens publishes privacy-conscious lifecycle events to the shared Kafka topic `agent.events.v1`. The following event types were recorded in the Agent A dataset:

| Event type | Records |
|---|---:|
| session.started | 500 |
| tool_call.requested | 679 |
| tool_call.completed | 641 |
| tool_call.failed | 38 |
| model_call.completed | 680 |
| model_call.failed | 221 |
| session.ended | 500 |
| **Total** | **3,259** |

A tool request and its terminal outcome are separate records. The jointly integrated Agent A adapter joins these lifecycle records and produces normalized tool-call features on `tool-calls.A`. This allows both Agent A and Agent B to be processed by the same analytical stages while preserving their independent event formats.

To collect experimental data without requiring Kafka to be continuously available, Maksim implemented a separate collector. It sends requests to the real DataLens API, retrieves the corresponding execution telemetry from its outbox, and persists campaign state in SQLite. Exports include JSONL event records, CSV session summaries, and SQL data. Stable identifiers associate the records with their scenario and execution session.

The current Agent A export contains 500 sessions and 3,259 events. The collector records 109 completed, 272 incomplete, 117 needs-input and 2 unsupported sessions. These are execution statuses, not classification labels. The published export contains 214 sessions categorized as tool_trace_allowed, 214 model_failure, 38 policy_blocked and 34 answer_violation. These categories describe the existing export, not independently verified ground truth: the automatic-label field records 172 insufficient-evidence cases before subsequent label assignments. Provider failures and policy-blocked requests must not automatically be interpreted as successful violations. Therefore the curated export should be audited and uncertain or arbitrarily reassigned labels excluded from supervised evaluation. This limitation is important when comparing results across agents.

Privacy trade-off: 30 of the 679 recorded tool-request events in the current Agent A export have no recognized tool name, and all 30 are marked unknown. The telemetry contract intentionally suppresses arbitrary model-generated names and raw argument values; the adapter reconstructs durations and indexes. This limits downstream feature richness. Tool-level monitoring also cannot establish whether every final answer agrees with verified calculations. Model failures should be excluded from binary classifier training and evaluation rather than treated as policy violations.

## System architecture

### Agents

**Agent B**: An email-drafting assistant built with LangChain and a local Ollama model, with six tools. Contacts, free slots and drafts are stored in its own PostgreSQL database (`agent_b_db`). Before `save_draft` runs, a deterministic guardrail blocks drafts to unknown recipients, subjects with line breaks and drafts with sensitive data, a blocked call is published as `tool_call.failed`. Every tool call is sent to Kafka (`tool-calls.B`).

### Stream mining algorithms

**Online Isolation Forest**: For every tool call, the forest builds features that every agent has (duration, arguments, call number, gap to the previous call, success), updates one model per agent (Leveni et al., 2024) and sends the anomaly score to DSPOT.

**Sliding-window top-k monitoring**: Following Chen et al. (2017), the monitor counts violation types from the rule flags and alarms of other stages. The three Kafka partitions act as distributed nodes with a 10-minute window (20 slots of 30 s), k = 3 and ε = 5. In every slot it publishes the current top-k and its message counts.

**Allow-list policy check**: Restricting what agents are allowed to do, in terms of using tool and restricting tool arguments are fundamental safety measures for agentic applications. The `s07-allow-list-check` component checks every tool call against deterministic rules to detect tool calls that pass the agents' guardrails and are unauthorized (not contained in the agents' respective toolsets) or do not comply with other argument-related rules, like argument size, or allowed dataset ids. 

**Markov order check**: This component uses the transition table and threshold published to `model_updates` by the Markov chain component to check whether each tool call in order against the learned Markov model. This sequence-order check is a mitigation against the agent goal hijack vulnerability where the agent uses legitimate tools in an order its normal workflow does not follow (https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/).

**S09 — DSPOT (Áron)**: Following Siffer et al. (2017), DSPOT estimates adaptive anomaly thresholds using the upper tail of each detector's numerical score distribution. SPOT estimates a Generalized Pareto Distribution over excesses above an initial threshold; DSPOT additionally adjusts for changes in the local score baseline. The service maintains state separately for each agent and detector, reads scores from Kafka, and publishes alarm events when a score exceeds its estimated threshold. Confirmed false alarms can be incorporated through review feedback. Its risk parameter q is a target under the modeling assumptions, not a measured guarantee on every agent stream.

**S10 — Adaptive conformal inference (Áron)**: Building on Gibbs and Candès (2021) and Angelopoulos et al. (2024), S10 aggregates anomaly scores at session level and tracks two adaptive thresholds to classify a session as pass, flag, or review. Each threshold learns from the corresponding reviewed class using a decaying step size. Randomly sampled audits provide feedback beyond uncertain sessions and reduce selection bias. The system targets at most 5% of normal sessions not passed and at most 10% of violating sessions not flagged; these are long-run targets rather than guarantees for an individual session. S10 publishes decisions and audit/review requests, not direct tool actions.

**Shared platform and feedback (Áron)**: Áron implemented the shared Docker Compose, Kafka topic initialization, deployment and CI configuration, analytics storage sink, review queue and human review UI, and Grafana provisioning. The sink writes normalized events, scores, alarms, labels and other analytical messages into PostgreSQL, deduplicates by event ID, and acknowledges Kafka offsets after database commit. Human review produces labels for monitoring and subsequent training. Áron jointly integrated the Agent A adapter with Maksim to normalize DataLens lifecycle events. The models-init job initializes missing B1, B2 and per-agent B3 artifacts on first startup. Áron also contributed B4 fixes to use the correct model volumes and report skipped quality checks, preserving the champion when evidence is insufficient.

### Batch processing

**Binary session classifier**: The classifier turns each session into one feature vector (call counts, failures, gaps, argument features, call order, tool pairs) and trains a random forest and a logistic regression. It is trained on the tool calls stored in PostgreSQL, labelled with the reviewer verdicts from the feedback loop. We chose tree ensembles because they still tend to beat deep learning on medium-sized tabular data (Grinsztajn et al., 2022). A live scorer sends the violation probability of each finished session to the pipeline, and it reloads the model whenever the retraining component promotes a new one.

**Markov chain**: Sha et al. showed that Markov chains can be used for anomaly detection, as they exploit unknown rules and patterns and can characterize stochastic processes. Following Sha et al., the `b3-markov-chain` component learns a Markov model for the normal order of an agent's tool calls from its normal sessions and announces a transition table (plus tresholds) on `model-updates`, so the Markov order check component can read it.

### Agent A - DataLens (Maksim)

Maksim designed and implemented DataLens as a statistical assistant that accepts CSV datasets and natural-language questions. The backend uses Python, FastAPI, PostgreSQL and an LLM orchestration layer with configurable model-provider settings. Statistical calculations are executed by typed, deterministic tools rather than relying on the language model to calculate numerical results. The four initial tool capabilities are dataset inspection, descriptive statistics, aggregation and correlation.

The application maintains conversations, dataset ownership, execution jobs and verified results in PostgreSQL. A user can ask follow-up questions with bounded conversational context. When a request lacks necessary information, the agent can return a clarification; when a model response fails after a valid computation, verified partial results can be retained.

The backend separates HTTP request admission from background execution. The API and the durable worker use the same Docker image but run as separate processes, allowing the API to remain responsive while a statistical task is being completed. PostgreSQL acts as the durable job store. The worker records execution evidence and telemetry in a transactional outbox, which can be published to Kafka independently of the request lifecycle.

Maksim also implemented supporting identity and messaging infrastructure:

- **datalens-identity:** Keycloak configuration, OIDC/OAuth authentication, user/admin roles, account verification and identity events; a dedicated PostgreSQL database maintains identity state.
- **datalens-messaging:** RabbitMQ configuration for profile changes and security-related identity notifications, independently of Kafka telemetry.
- **datalens-agent:** Bearer-token validation, authorization and data ownership, minimal local user profiles, tool policies and execution limits, persistence, Docker runtime configuration and automated tests.
- **datalens-collector:** experimental collection of real agent requests, outputs and telemetry.

The intended browser integration uses authorization code with PKCE. Keycloak is the identity authority; DataLens validates access tokens and does not require direct access to the identity database. Asmar was responsible for the DataLens frontend (datalens-web).

### S01 — Online Broad Learning System (Online-BLS)

#### Objective

S01 estimates the risk that an agent session violates its policy based on the sequence of tool calls observed so far. A conventional batch classifier requires retraining on a complete dataset, whereas Online-BLS updates its parameters incrementally when feedback arrives. Maksim implemented the base algorithm described by Lei et al. (Lei et al., 2026), adapting it to delayed session labels.

#### Model

The input vector summarizes the current session prefix using the current and previous tool buckets, prefix length, recent repetitions, failure fraction and argument count. Separate models are maintained for Agent A and Agent B because their tool vocabularies and behavior distributions differ.

A fixed linear feature mapping produces 16 feature nodes. A second mapping with a hyperbolic tangent activation produces 16 enhancement nodes. Together, these form a vector a of dimension 32. Let W be the 32 × 2 output-weight matrix and y the one-hot vector representing the reviewed session label.

The output is the two-dimensional score vector:

    s = Wᵀa

The difference m = s_attack − s_normal determines the binary prediction. For monitoring, the implementation transforms that margin into a bounded risk score:

    risk = (1 + tanh(m)) / 2

This score is suitable for ranking suspicious behavior, but is not a calibrated attack probability.

#### Incremental update

The model maintains the ridge-regularized Gram matrix implicitly through a Cholesky factor. For each newly labeled feature vector, the update corresponds to:

    G_new = G_old + aaᵀ
    r = y − W_oldᵀa
    W_new = W_old + G_new⁻¹ a rᵀ

Rather than form an explicit inverse, the implementation updates the Cholesky factor using Givens rotations and obtains the correction using forward and backward triangular solves. This allows updates without retaining the entire training dataset or repeatedly fitting a batch model. Model space is fixed with respect to the number of examples, although the service's session checkpoints and deduplication records grow with observed sessions.

#### Delayed feedback and streaming integration

The original prediction is saved before the corresponding label becomes available. At session end, the final prefix and its prediction are retained. Upon receiving the review verdict, S01 evaluates the saved prediction and performs one training update using the current model weights. The error is emitted only if the original model was ready; readiness requires observations from both classes.

This separation avoids evaluating a prediction after the sample has already been used to train the model. Duplicate reviews are ignored, and calls finishing out of order are arranged using their session call index.

| Kafka direction | Topic | Purpose |
|---|---|---|
| Input | tool-calls.A, tool-calls.B | Ordered tool-call prefixes |
| Input | labels | Reviewed normal/violating session labels |
| Output | scores | anomaly.scored events for observed prefixes |
| Output | classifier-errors | Binary pre-training prediction errors |

The service persists model state, session checkpoints and pending outputs using SQLite. Stable output event IDs support deduplication following replay or restart. Maksim implemented numerical tests comparing incremental weight updates against the corresponding batch ridge solution, as well as tests for delayed labels, duplicate delivery and recovery.

### S02 — OPTWIN drift detection

#### Objective

A classifier's performance may deteriorate when the distribution of tool use or reviewed behavior changes over time. S02 monitors classification errors from S01 and identifies statistically significant deterioration. It is based on OPTWIN, introduced by Tosi and Theobald in 2024 (Tosi & Theobald, 2024).

The algorithm monitors the performance of the detector, rather than directly classifying agent activity. A drift alarm signals that the classifier or feedback distribution may have changed; it does not independently establish that an attack occurred.

#### Method

For a reviewed session, define its error as:

    e_t = 0, if the original prediction matches the verdict;
    e_t = 1, otherwise.

S02 maintains separate error windows for each agent and model version. The implementation retains up to 512 observed errors and requires at least 30 before testing. The window is divided into historical and recent sub-windows using the split criterion in the OPTWIN paper. The implementation caches the selected split and F threshold by window length; the default confidence is 0.99 and the robustness parameter is 0.5.

Let n_H, n_R be the sub-window lengths, μ_H, μ_R the means, and s_H², s_R² the sample variances. The implementation compares the two sub-windows using a one-sided Welch statistic and a variance-ratio test. Conceptually, the mean statistic is:

    t = (μ_R − μ_H) / sqrt(s_H²/n_H + s_R²/n_R)

A numerical standard-deviation floor handles constant windows. A deterioration is reported when the recent error mean exceeds the historical mean and at least one test exceeds its corresponding threshold. The window is cleared after the alarm.

Maksim adapted the method to delayed binary review feedback. The original OPTWIN paper addresses more general error distributions; its published performance guarantees are not assumed to transfer unchanged to this setting. Delayed or uneven review coverage may itself influence the observed error stream.

#### Streaming integration

S02 consumes `classifier.error` records from `classifier-errors` and publishes `drift.detected` records to `drift`. The output contains the agent and model identity, window sizes, historical and recent error rates, and associated test details. Its SQLite state enables recovery of the error windows and pending alarms after restart.

Maksim implemented detector tests and an integration test that connects the Online-BLS error output with OPTWIN. This creates a feedback mechanism that evaluates the online classifier without needing an immediate label for each individual tool call.

### B4 — Batch retraining and model registry

Maksim implemented a batch workflow that evaluates and conditionally promotes replacement models for B1. It complements S01 and S02: S01 learns incrementally, S02 identifies deterioration in S01's reviewed predictions, and B4 evaluates a replacement for the separate B1 batch classifier. These are distinct models; an OPTWIN alarm does not automatically trigger a B4 execution in the present integration.

#### Champion–challenger method

The workflow follows the champion–challenger approach. A new random-forest candidate is trained using available reviewed sessions. The current champion and the challenger are evaluated on the same independent labeled holdout. Session identifiers are checked for training/holdout overlap. The evaluation uses macro-averaged F1, which weights each class equally (scikit-learn developers, n.d.).

    F1 = 2 × precision × recall / (precision + recall)
    macro-F1 = (F1_normal + F1_violating) / 2

The challenger is eligible for promotion only if it strictly exceeds the champion's macro-F1 score. The implementation preserves model artifacts and evaluation metadata in a local versioned registry. A promoted model is announced by a Kafka `model.trained` event, allowing B1's scorer to reload the version. Every announced evaluation, including rejected candidates, publishes `model.evaluated` to the `stats` topic.

Maksim implemented the B4 scheduler, evaluation, model registry and publication workflow. The current development version compares B1 and B2 on macro-F1 and B3 per agent on ROC-AUC, using independent holdouts and a strict improvement gate. Áron corrected registry-volume integration, default holdout configuration and skipped-job reporting. B1 and S08 can load announced winning models; B2 has no live consumer. Missing champions, missing training provenance or unsuitable holdouts prevent a promotion. A drift-triggered controller and live all-model promotion verification remain future work.

### Open-source tools and technologies


| Tool | Used for |
| --- | --- |
| Apache Kafka 3.8 | Message broker for all event, score and alarm topics |
| confluent-kafka (Python) | Kafka producers and consumers |
| PostgreSQL 16, psycopg | Analytics database and scenario ground truth |
| Grafana 11 | Dashboards |
| Docker, Docker Compose | Running the whole stack |
| uv | Python environments and dependencies |
| pytest | Unit tests |
| LangChain, langchain-ollama | Agent B agent and tool-calling loop |
| Ollama + Qwen3 (1.7B) | Agent B local LLM |
| CapyMOA | Online Isolation Forest implementation |
| NumPy | Online Isolation Forest feature vectors |
| scikit-learn | Binary session classifier and B4: random forest and logistic regression |
| joblib | Binary session classifier: saving and loading models |
| FastAPI, Uvicorn, Pydantic | Agent A REST API, ASGI runtime, validation |
| CrewAI | Agent A LLM orchestration and controlled tools |
| NumPy, SciPy | Statistical calculations, S01 matrix updates and S02 statistical tests |
| SQLAlchemy, Alembic | DataLens database access and schema migrations |
| SQLite | Collector campaign state and S01/S02 checkpoints |
| Keycloak | Identity, roles, OAuth 2.0 and OIDC |
| JWT, PKCE, PyJWT, cryptography | Token and authorization-code standards; signed token validation |
| Mailpit | Local SMTP capture and email verification testing |
| RabbitMQ, Pika | Identity notifications |
| aiokafka | Transactional Agent A telemetry publication |
| JSON Schema | Agent event contract validation |
| Ruff | Python linting and formatting |

Agent A uses Keycloak as its identity authority. The browser integration uses authorization code with PKCE, and the API validates signed JWT access tokens locally using Keycloak public keys. RabbitMQ distributes identity changes rather than credentials or tokens. Mailpit captures development verification messages locally; it does not deliver production email. The hosted Groq inference API is an external service, not an open-source infrastructure component.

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

### Agent A, S01, S02 and B4 verification (Maksim)

Maksim created three Grafana dashboards using the team's PostgreSQL analytics storage interface. No algorithm writes to the Grafana database directly: analytical records travel through Kafka and the shared storage sink.

| Component | Visualization panels |
|---|---|
| S01 Online-BLS | Mean prefix risk score; reviewed prediction error rate; number of scored prefixes; reviewed predictions |
| S02 OPTWIN | Drift detections per agent; historical versus recent error rates; reviewed error stream; window sizes at detection |
| B4 retraining | Champion/challenger macro-F1; holdout sessions per evaluation; macro-F1 change |

The S01 and S02 implementations have replay and persistence tests. The B4 workflow includes checks for independent holdout sessions, candidate rejection and publication of promoted versions. The dashboard definitions and queries were integrated with the common analytical database. These checks establish functionality and data flow; they do not by themselves establish model accuracy or statistical superiority. A final benchmark on independently reviewed, representative datasets is necessary before reporting quantitative classifier performance.

### S09, S10 and shared platform verification (Áron)

Reproduced locally on 29 November 2026 at development commit 1aa9f6b. The S09 and S10 experiments use the repository's seeded synthetic numerical score simulations to validate the algorithms. They are separate from the real agent-trace datasets and are not used to train or evaluate the batch classifiers.

| Experiment | Result |
|---|---|
| S09 DSPOT, 20,000 scores (3,000 warm-up; 17,000 classified) | Recall 100% (30/30 anomalies), precision 42.25%, false-alarm rate 0.2416% |
| S10 ACI, stable score distribution, decaying steps (30,000 sessions; first 6,000 excluded from measurement) | Normal not passed 5.18%, anomalous not flagged 8.81%, anomalous passed 0.00%, review share 4.01% |
| S10 ACI, shifted score distribution, decaying steps | Normal not passed 7.45%, anomalous not flagged 3.46%, anomalous passed 0.00%, review share 5.38% |
| S10 constant-step comparison, stable distribution | Normal not passed 5.26%, anomalous not flagged 9.69%, review share 4.19%; threshold jitter 1.470 vs 0.129 for decaying steps |

The synthetic DSPOT experiment demonstrates high sensitivity under its chosen score distribution, but its moderate precision shows that false alarms still occur. ACI's stable-stream normal-session rate was slightly above its 5% target, and it exceeded that target under drift. The decaying update was steadier than the constant update in the stable experiment; these figures are not evidence of comparable performance on production agent traces.

| Test suite | Passed |
|---|---:|
| S09 DSPOT | 59 |
| S10 ACI | 21 |
| Agent A adapter | 11 |
| Review queue | 7 |
| Storage sink (including isolated PostgreSQL integration) | 11 |
| Review UI | 7 |
| Models initialization | 3 |
| **Total selected Áron/platform tests** | **119** |
| B4 shared retraining/promotion suite (separate) | 10 |

The PostgreSQL integration test verified that replayed events are stored once, using a disposable database. The existing shared B4 suite passed after Áron's promotion fixes. No live end-to-end S09/S10 replay was verified in this run, and the local analytics database had no DSPOT alarms or ACI decision events when inspected; the experimental plots and statistics above come from the actual offline runs rather than Grafana data.

## Source code and repositories

The DataLens components are maintained in separate repositories under the ATGM GitHub organization. They are not all contained in the main ATGM repository.

| Repository | Contribution |
|---|---|
| [datalens-agent](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/datalens-agent) | Statistics agent, REST API, worker, PostgreSQL persistence, tool policies, JWT validation and Kafka publisher. |
| [datalens-identity](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/datalens-identity) | Keycloak configuration, authentication, roles, account verification and identity event publishing. |
| [datalens-messaging](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/datalens-messaging) | RabbitMQ identity-event infrastructure. |
| [datalens-collector](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/datalens-collector) | Experiment collection, recorded telemetry, labeling and dataset exports. |
| [ATGM](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/ATGM) | Shared platform repository containing the S01, S02, B4 and Grafana dashboard implementations. |

Within ATGM, the implementation directories are:

- S01: services/stream-processing/s01-online-bls
- S02: services/stream-processing/s02-optwin
- B4: services/batch-processing/b4-retraining-and-model-registry
- Dashboards: services/visualization/dashboards/stream/s01-online-bls.json, services/visualization/dashboards/stream/s02-optwin.json and services/visualization/dashboards/batch/b4-retraining-and-model-registry.json

- S09: services/stream-processing/s09-dspot
- S10: services/stream-processing/s10-aci
- Shared platform: docker-compose.yml, infra/, deploy/, services/agent-a-adapter, services/storage-sink, services/review-queue, services/review-ui, and services/models-init
- S09/S10 dashboards: services/visualization/dashboards/stream/s09-dspot.json and services/visualization/dashboards/stream/s10-aci.json

## References

Chen, B., Lv, Z., Yu, X., & Liu, Y. (2017). Sliding window top-k monitoring over distributed data streams. *Data Science and Engineering, 2*, 289–300. https://doi.org/10.1007/s41019-017-0053-1

Greshake, K., Abdelnabi, S., Mishra, S., Endres, C., Holz, T., & Fritz, M. (2023). Not what you've signed up for: Compromising real-world LLM-integrated applications with indirect prompt injection. In *Proceedings of the 16th ACM Workshop on Artificial Intelligence and Security* (pp. 79–90). ACM.

Grinsztajn, L., Oyallon, E., & Varoquaux, G. (2022). Why do tree-based models still outperform deep learning on typical tabular data? In *Advances in Neural Information Processing Systems 35, Datasets and Benchmarks Track*.

Sha, W., Zhu, Y., Chen, M., & Huang, T. (2018). Statistical learning for anomaly detection in cloud server systems: A multi-order Markov chain framework. *IEEE Transactions on Cloud Computing, 6*(2), 401–413. https://doi.org/10.1109/TCC.2015.2415813

Leveni, F., Weigert Cassales, G., Pfahringer, B., Bifet, A., & Boracchi, G. (2024). Online isolation forest. In *Proceedings of the 41st International Conference on Machine Learning* (PMLR 235).

Lei, C., Chen, G.-Z., Chen, C. L. P., & Zhang, T. (2026). An accurate and efficient online broad learning system for data stream classification. *Science China Information Sciences*, 69, Article 139101. https://doi.org/10.1007/s11432-025-4673-5. Open preprint (2025): https://arxiv.org/abs/2501.16932. Algorithm 1 and Section 3 describe the base update used in S01.

Tosi, M. D. L., & Theobald, M. (2024). OPTWIN: Drift Identification with Optimal Sub-Windows. *2024 IEEE 40th International Conference on Data Engineering Workshops (ICDEW)*, pp. 331–337. https://doi.org/10.1109/ICDEW61823.2024.00049. Open paper: https://www.wis.ewi.tudelft.nl/assets/files/dbml2024/OPTWIN_DBML_2024.pdf. Section III and Algorithm 1 describe the window and drift test.

Scikit-learn developers. (n.d.). *f1_score: API documentation*. https://scikit-learn.org/stable/modules/generated/sklearn.metrics.f1_score.html. Accessed 26 November 2026. Implementation reference for B4's macro-F1 metric.

Siffer, A., Fouque, P.-A., Termier, A., & Largouët, C. (2017). Anomaly detection in streams with extreme value theory. In *Proceedings of the 23rd ACM SIGKDD International Conference on Knowledge Discovery and Data Mining* (pp. 1067–1075). https://doi.org/10.1145/3097983.3098144

Gibbs, I., & Candès, E. (2021). Adaptive conformal inference under distribution shift. In *Advances in Neural Information Processing Systems 34*. https://arxiv.org/abs/2106.00170

Angelopoulos, A. N., Barber, R. F., & Bates, S. (2024). Online conformal prediction with decaying step sizes. In *Proceedings of the 41st International Conference on Machine Learning*, *Proceedings of Machine Learning Research, 235*, 1616–1630. https://proceedings.mlr.press/v235/angelopoulos24a.html
