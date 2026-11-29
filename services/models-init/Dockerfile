# Built from the repository root (it installs the B1, B2 and B3 packages).
FROM python:3.12-slim
COPY services/batch-processing/b1-binary-classifier /opt/atgm/b1
COPY services/batch-processing/b2-violation-type-classifier /opt/atgm/b2
COPY services/batch-processing/b3-markov-chain /opt/atgm/b3
RUN pip install --no-cache-dir '/opt/atgm/b1[kafka]' '/opt/atgm/b2[kafka]' '/opt/atgm/b3[kafka]'
WORKDIR /app
COPY services/models-init/init_models.py .
ENTRYPOINT ["python", "init_models.py"]
