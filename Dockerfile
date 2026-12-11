# Vipani — container image for Hugging Face Spaces (Docker SDK).
#
# The whole application is one process: FastAPI serves the API and the static
# frontend from the same origin, so there is no separate web server and no
# build step. The directory layout must be preserved, because app/config.py
# resolves ROOT_DIR two levels above itself and finds frontend/ and ml/ from
# there.

FROM python:3.11-slim

# Spaces runs the container as uid 1000. Everything the app writes — the
# SQLite file above all — has to belong to that user or the first write fails.
RUN useradd -m -u 1000 appuser

WORKDIR /app

# Dependencies first, so a code change does not reinstall the world.
COPY --chown=appuser:appuser requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir -r requirements.txt

COPY --chown=appuser:appuser backend/   ./backend/
COPY --chown=appuser:appuser frontend/  ./frontend/
COPY --chown=appuser:appuser ml/models/ ./ml/models/

USER appuser

# Spaces routes public traffic to 7860.
ENV PORT=7860 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

EXPOSE 7860

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "7860", "--app-dir", "backend"]
