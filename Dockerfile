FROM python:3.12-slim

WORKDIR /app

# Install FastAPI server deps + package in editable/standard mode
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY api ./api

RUN pip install --no-cache-dir -r api/requirements.txt && \
    pip install --no-cache-dir .

RUN useradd --create-home app
USER app

EXPOSE 8000

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]