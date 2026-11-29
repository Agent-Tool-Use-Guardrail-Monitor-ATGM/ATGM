FROM python:3.12-slim
# main.py finds dataset/ four folders up, so keep the repository layout: /repo/services/agent-b
WORKDIR /repo/services/agent-b
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .
ENV PYTHONPATH=/repo/services/agent-b/src
ENTRYPOINT ["python", "-m", "agent_b.main"]
CMD ["--prompt", "interactive"]
