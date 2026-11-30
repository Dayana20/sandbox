FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Git is required to install cloud-storage-api from GitHub
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
# The agent service runs from the same image as a second process:
#   python -m uvicorn services.agent.app:create_app --factory --host 0.0.0.0 --port 8001
COPY services ./services
COPY main.py ./main.py
# The operations view and the alert checker, run inside the container:
#   docker compose exec api python -m scripts.observability.status --agent http://127.0.0.1:8001
COPY scripts/__init__.py ./scripts/__init__.py
COPY scripts/observability ./scripts/observability
# Database migrations, run with: docker compose exec api alembic upgrade head
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations

RUN useradd --system --uid 10001 appuser
USER appuser

EXPOSE 8000

# --no-access-log: uvicorn's own line prints the raw URL, query string
# included. app.main writes a separate line with the method, route template,
# status, duration and request id, and also disables uvicorn's logger, so a
# start command that forgets this flag still does not log document paths.
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
