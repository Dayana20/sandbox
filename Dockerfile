FROM python:3.14.10-slim-trixie@sha256:080b4f1282edb604b21e61dfca35d1d215ed6cd1c17de27ccfc34e6fadc4ee49 AS dependency-builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY requirements-runtime.txt /tmp/requirements-runtime.txt
COPY scripts/verify_partner_provenance.py /tmp/verify_partner_provenance.py

RUN python /tmp/verify_partner_provenance.py \
    --requirements /tmp/requirements-runtime.txt \
    --remote-only

RUN pip install --no-cache-dir \
    --target /opt/site-packages \
    -r /tmp/requirements-runtime.txt

RUN PYTHONPATH=/opt/site-packages python /tmp/verify_partner_provenance.py \
    --requirements /tmp/requirements-runtime.txt \
    --output /opt/partner-provenance.json


FROM python:3.14.10-slim-trixie@sha256:080b4f1282edb604b21e61dfca35d1d215ed6cd1c17de27ccfc34e6fadc4ee49 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY --from=dependency-builder /opt/site-packages /usr/local/lib/python3.14/site-packages
COPY --from=dependency-builder /opt/partner-provenance.json /usr/local/share/partner-provenance.json

COPY app ./app
# The agent service runs from the same image as a second process:
#   python -m uvicorn services.agent.app:create_app --factory --host 0.0.0.0 --port 8001
COPY services ./services
COPY main.py ./main.py
# The optional Slack bot (clients/slack) runs from the same image as a third process:
#   python -m uvicorn docbot.app:create_app --factory --host 0.0.0.0 --port 8002
# It imports the CLI's HTTP clients and documentagent.formatter, for the step labels and faces it shows in Slack.
# The formatter imports rich, which requirements-runtime.txt pins for that reason. The CLI's keyring is never imported.
COPY clients/cli/documentagent ./documentagent
COPY clients/slack/docbot ./docbot
# scripts/deploy_release.py runs the Slack service only from an image that says it contains the bot.
LABEL org.docstore.slack-bot="1"
# The operations view and the alert checker, run inside the container:
#   docker compose exec api python -m scripts.observability.status --agent http://127.0.0.1:8001
COPY scripts/__init__.py ./scripts/__init__.py
COPY scripts/observability ./scripts/observability
# Database migrations, run with: docker compose exec api alembic upgrade head
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations
# The database scripts and the release checks call `alembic` by name. Packages
# are installed with --target, which puts no command on PATH.
RUN printf '%s\n' '#!/bin/sh' 'exec python -m alembic "$@"' > /usr/local/bin/alembic \
    && chmod 0755 /usr/local/bin/alembic

RUN useradd --system --uid 10001 appuser
# The alert checker appends its history here by default
# (docs/OBSERVABILITY.md). It lasts only as long as the container.
RUN install -d -o appuser /app/docs/evidence/observability
USER appuser

EXPOSE 8000

# --no-access-log: uvicorn's own line prints the raw URL, query string
# included. app.main writes a separate line with the method, route template,
# status, duration and request id, and also disables uvicorn's logger, so a
# start command that forgets this flag still does not log document paths.
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
