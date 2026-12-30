FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN useradd --system --uid 10001 --create-home app \
    && mkdir /data \
    && chown app:app /data

COPY --chown=app:app hub.py /app/hub.py

USER app

VOLUME ["/data"]
EXPOSE 8080

CMD ["python", "hub.py", "--port", "8080", "--data-dir", "/data"]
