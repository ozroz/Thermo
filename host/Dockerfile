# Host image: arm64 (full Python ecosystem). On the Mac it builds natively too.
ARG BASE_IMAGE=arm64v8/python:3.11-slim-bookworm
FROM ${BASE_IMAGE}

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    HOST_PORT=8000 \
    DB_PATH=/data/thermo.db

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

EXPOSE 8000
CMD ["python", "-m", "app.main"]
