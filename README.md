# ATGM: Agent Tool-Use Guardrail Monitor

ATGM monitors tool-use telemetry from two LLM agents: DataLens (Agent A, statistical analysis) and Email Emilio (Agent B, email drafting). Kafka delivers events to independent stream-processing services, which score behaviour and flag anomalies or policy violations. A storage sink persists results in PostgreSQL for Grafana and batch jobs. Monitoring is asynchronous; each agent owns its own execution policies. The design is in [docs/architecture_and_team_work_plan.md](docs/architecture_and_team_work_plan.md). How the data flows through Kafka and where it is stored: [docs/data-flow-and-storage.md](docs/data-flow-and-storage.md).

## Current architecture

```mermaid
flowchart LR
    UI[DataLens web] -->|OIDC / PKCE| ID[Keycloak]
    UI -->|Bearer JWT| A[DataLens API + worker]
    ID -->|Identity events| RMQ[RabbitMQ]
    RMQ --> A
    A --> ADB[(Agent PostgreSQL / outbox)]
    ADB --> PUB[Kafka publisher]
    PUB --> RAW[agent.events.v1]
    RAW --> AD[Agent A adapter]
    AD --> TA[tool-calls.A]
    B[Agent B / Email Emilio] --> TB[tool-calls.B]
    TA --> SM[S01-S10 / stream processing]
    TB --> SM
    SM --> OUT[Kafka analytical topics]
    TA --> SINK[Storage sink]
    TB --> SINK
    OUT --> SINK
    SINK --> DB[(analytics_db)]
    DB --> G[Grafana]
    DB --> BATCH[B1-B4 / batch jobs]
    BATCH -->|Model updates and evaluations| OUT
    OUT --> REVIEW[Review queue / UI]
    REVIEW -->|Labels| OUT
```

Agent A has its own PostgreSQL databases for application and identity state. RabbitMQ is dedicated to identity notifications; Kafka is dedicated to monitoring telemetry. The adapter normalizes DataLens lifecycle events into the shared tool-call schema. It reconstructs call duration and ordering and intentionally preserves redacted or unknown tool names rather than inventing them.

For detailed contracts, see [Agent A integration](services/agent-a/README.md), [adapter](services/agent-a-adapter/README.md), [data flow and storage](docs/data-flow-and-storage.md), and the [project report](ATGM_report.md).

### Analytics components

| Owner | Stream pipelines | Batch contribution |
|---|---|---|
| Maksim | S01 Online-BLS; S02 OPTWIN | B4 champion/challenger model retraining |
| Fanni | S03 sliding-window top-k; S04 Online Isolation Forest | B1 binary session classifier |
| Asmar | S05 SpaceSaving; S06 KSWIN | B2 violation-type classifier |
| Ági | S07 allow-list; S08 Markov order | B3 Markov chain |
| Áron | S09 DSPOT; S10 adaptive conformal inference | Shared platform, storage and review infrastructure |

B4 currently evaluates replacement models for B1, not the LLM or every detector. S01 updates incrementally from reviewed labels, while S02 detects deterioration in S01's prediction errors. An automatically connected drift-triggered B4 scheduler has not been demonstrated. Grafana reads the PostgreSQL analytics database through a read-only account.

## Run the platform

Requires Docker with Compose (Docker Desktop on Windows/macOS). Clone this repository and work from its root. The default stack starts the monitoring platform; batch jobs and mocks require their respective profiles.

```bash
cp .env.example .env        # first time only: set your own passwords in .env (never committed)
docker compose up -d        # start Kafka, PostgreSQL, Grafana
docker compose down         # stop; preserve volumes
```

| What | Where |
|---|---|
| Kafka UI | http://localhost:8080 |
| Grafana | http://localhost:3000 (user `admin`, password from `.env`) |
| Review UI | http://localhost:8501 (label the sessions ACI sends to review) |
| Kafka | `localhost:29092` from your PC, `kafka:9092` from containers |
| PostgreSQL | `localhost:5432`; each service has its own database (see `infra/postgres/init.sh`) |

### Agent integration

For a live DataLens run, start this platform first, then the separate Identity, Messaging and Agent repositories. Follow [DataLens local development](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/datalens-agent/blob/main/LOCAL_DEVELOPMENT.md) and the [Agent A integration guide](services/agent-a/README.md). The DataLens `compose.atgm.yaml` overlay starts the Kafka publisher on the ATGM network. The collector is a separate experiment CLI, not a runtime dependency. If the hosted LLM quota is unavailable, recorded real sessions can be replayed for demonstration; a replay is not a new live agent execution.

The Agent B implementation and local launch instructions are in [services/agent-b](services/agent-b/README.md). Its runtime is separate from the default monitoring stack.

The Agent A recorded dataset is under [dataset/agent_a](dataset/agent_a). Preserve evidence and label provenance; provider failures and uncertain labels should not be treated as confirmed violations for training or evaluation.

## Connecting a service from another repository

The platform runs on a Docker network named `atgm`. A service in a separate repository joins this network in addition to its own private network, then reaches Kafka at `kafka:9092`:

```yaml
services:
  publisher:
    networks: [default, atgm]
networks:
  atgm:
    external: true
```

Start the ATGM platform first (`docker compose up -d` here), then the other repository's services. Attach only its Kafka-facing publisher to both `default` and `atgm`; do not attach private databases unnecessarily.

## Running on the shared server

All ports are published on `127.0.0.1` only, so Kafka, PostgreSQL, kafka-ui (which has no login) and Grafana are not reachable from the network. From your PC, open an SSH tunnel and use the usual `localhost` addresses while it is open:

```bash
ssh -L 8080:localhost:8080 -L 3000:localhost:3000 -L 8501:localhost:8501 -L 29092:localhost:29092 <user>@<server>
```

All platform services restart automatically after a server reboot (`restart: unless-stopped`).

## Repository layout

```
docker-compose.yml          everything that runs: platform, services, mocks (profile)
infra/                      platform configuration used by the containers: Kafka topics, database setup, Grafana provisioning
deploy/                     deployment targets: azure/ (one VM, scripted), k8s/ (stretch goal)
services/
  agent-a/                  pointer only: Agent A lives in its own repository (see below)
  agent-a-adapter/          Agent A telemetry (agent.events.v1) -> tool-calls.A, plus a replayer of recorded sessions (Áron)
  agent-b/                  Agent B, e-mail drafting agent (Fanni, Ági)
  scenario-generator/       Áron
  mocks/                    temporary stand-ins for agents and detectors (Áron)
  review-queue/             review queue with a simulated reviewer (Áron)
  review-ui/                web page for human reviewers: label the sessions ACI sends to review (Áron)
  storage-sink/             copies Kafka events into analytics_db for Grafana and batch jobs (Áron)
  stream-processing/        stream stages S01-S10, two per member (see its README)
  batch-processing/         batch jobs B1-B4: classifiers, Markov chain, retraining
  visualization/            Grafana dashboards: overview + one per algorithm, each owned by its author
docs/                       design documents, work plan, timeline and figures
```

### Team repositories

| Repository | Contents | Owners |
|---|---|---|
| [ATGM](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/ATGM) (this one) | Shared platform, Agent B, scenario generator, stream processing, docs | all |
| [datalens-agent](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/datalens-agent) | Agent A, statistics/calculator agent (FastAPI + CrewAI) | Maksim |
| [datalens-identity](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/datalens-identity) | Keycloak Identity, roles, OIDC and Mailpit email verification | Maksim |
| [datalens-messaging](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/datalens-messaging) | RabbitMQ infrastructure for identity events | Maksim |
| [datalens-collector](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/datalens-collector) | Experiment collection, session labels and recorded event exports | Maksim |
| [datalens-web](https://github.com/Agent-Tool-Use-Guardrail-Monitor-ATGM/datalens-web) | DataLens browser frontend | Asmar |

Work happens on the `development` branch: create a feature branch from it and open a pull request into `development`.

## CI/CD

Every service has its own GitHub Actions pipeline (`.github/workflows/<service>.yml`). It runs only when that service's folder changes, so services don't depend on each other. All pipelines share one template, `.github/workflows/_service.yml`:

| Step | On a pull request | On a merge to `development` / `main` |
|---|---|---|
| lint (ruff) | warnings on the PR, never fails | same |
| tests (pytest) | ✅ | ✅ |
| Docker image build | ✅ (checks that it builds) | ✅ |
| push to GHCR | – | ✅ `ghcr.io/agent-tool-use-guardrail-monitor-atgm/<image>`, tagged with the commit SHA and the branch name |

To add a pipeline for a new service, copy e.g. `.github/workflows/s09-dspot.yml` and change the name, path and image (plus `java: true` or `postgres: true` if its tests need them).

`.github/CODEOWNERS` maps every folder to its owner, so GitHub asks the right person to review a PR.

## Team rules

1. Work in your own `services/` folder. Changes to `infra/` or topic names: tell the team first.
2. ATGM monitoring services exchange telemetry through Kafka. DataLens uses HTTP/OIDC and RabbitMQ for its separate application and identity boundaries. Keep service-owned databases private; the shared analytics database is the designated read interface for batch jobs and Grafana.
3. Keep your algorithm free of Kafka and database code (ports & adapters), so it can be tested and run on datasets.
4. Configuration comes from environment variables. Never commit passwords: they go in `.env`, which is git-ignored.
5. For ATGM, work on a branch and open a pull request into `development`. Separate DataLens repositories use their own feature-branch PRs into `main`. Require CI before merging.


