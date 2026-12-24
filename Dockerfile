FROM python:3.12-slim

WORKDIR /app

# Install FastAPI server deps + package in editable/standard mode
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY api ./api

RUN pip install --no-cache-dir -r api/requirements.txt && \
    pip install --no-cache-dir .

RUN useradd --create-home app
RUN mkdir /data && chown app /data
ENV RUNS_DB=/data/runs.db
USER app

EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
