FROM python:3.12-slim
WORKDIR /app
COPY services/batch-processing/b1-binary-classifier /opt/atgm/services/batch-processing/b1-binary-classifier
COPY services/batch-processing/b2-violation-type-classifier /opt/atgm/services/batch-processing/b2-violation-type-classifier
COPY services/batch-processing/b3-markov-chain /opt/atgm/services/batch-processing/b3-markov-chain
RUN pip install --no-cache-dir '/opt/atgm/services/batch-processing/b1-binary-classifier[db,kafka]' '/opt/atgm/services/batch-processing/b2-violation-type-classifier[db,kafka]' '/opt/atgm/services/batch-processing/b3-markov-chain[db,kafka]'
COPY services/batch-processing/b4-retraining-and-model-registry /app
ENTRYPOINT ["python", "retrain_all.py"]
