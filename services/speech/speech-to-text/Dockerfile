# Build from the bundle made by scripts/package.sh:
#   scripts/package.sh && docker build build/speech-speech-to-text
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY common ./common
COPY main.py ./

RUN useradd --system --uid 10001 app
USER app

EXPOSE 8080
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080} --ws-max-size 65536 --no-server-header"]
