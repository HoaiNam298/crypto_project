FROM python:3.13.17-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/backend
WORKDIR /app
COPY backend/requirements.lock backend/requirements.lock
RUN python -m pip install --no-cache-dir -r backend/requirements.lock \
    && useradd --uid 10001 --create-home appuser
COPY backend backend
COPY alembic.ini pyproject.toml ./
USER appuser
CMD ["python", "-m", "uvicorn", "app.main:application", "--factory", "--host", "0.0.0.0", "--port", "8000"]
