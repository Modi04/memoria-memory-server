FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV MEMORIA_DB_PATH=/app/data/memoria.db

WORKDIR /app

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

RUN groupadd --system memoria \
    && useradd --system --gid memoria memoria \
    && mkdir -p /app/data \
    && chown -R memoria:memoria /app

COPY --chown=memoria:memoria server.py .

USER memoria

EXPOSE 8000

CMD ["python", "server.py"]
