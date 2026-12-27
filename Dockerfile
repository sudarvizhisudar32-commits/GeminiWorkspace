FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY core.py server.py .
ENV WORKSPACE_DB=/data/workspace.db
VOLUME ["/data"]
EXPOSE 8080
CMD ["sh", "-c", "exec gunicorn --workers 1 --threads 8 --timeout 180 --bind 0.0.0.0:${PORT:-8080} server:app"]
