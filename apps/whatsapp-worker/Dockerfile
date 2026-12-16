# Build from the bundle made by scripts/package.sh:
#   scripts/package.sh && docker build build/whatsapp-worker
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY common ./common
COPY worker.py ./

RUN useradd --system --uid 10001 app
USER app

# Stops on SIGTERM after finishing its jobs. A job cut off is retried when its lease lapses.
CMD ["python", "worker.py"]
