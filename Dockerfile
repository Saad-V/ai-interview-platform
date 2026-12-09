FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DOCUMENT_STORAGE_ROOT=/var/lib/aiin/documents
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --uid 10001 --user-group aiin \
    && install -d -o aiin -g aiin /var/lib/aiin/documents

COPY alembic.ini .
COPY alembic alembic
COPY app app

USER 10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
