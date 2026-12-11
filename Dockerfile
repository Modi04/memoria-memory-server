FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIP_NO_CACHE_DIR=1
ENV HOME=/tmp
ENV MEMORIA_DB_PATH=/tmp/memoria/memoria.db

WORKDIR /app

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt \
    && python -m pip check

RUN groupadd --gid 10001 memoria \
    && useradd --uid 10001 --gid 10001 \
       --no-create-home --shell /usr/sbin/nologin memoria

COPY server.py /app/server.py

RUN chmod 755 /app \
    && chmod 644 /app/server.py

USER 10001:10001

EXPOSE 8000

CMD ["python", "-u", "/app/server.py"]
