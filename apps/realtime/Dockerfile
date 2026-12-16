FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY ws_server.py ./

# Expose port 8080
EXPOSE 8080

# Run the server with uvicorn
CMD ["uvicorn", "ws_server:app", "--host", "0.0.0.0", "--port", "8080"]
