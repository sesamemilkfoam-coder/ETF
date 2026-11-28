FROM python:3.12-slim
WORKDIR /app
COPY server.py matching.py schema.sql workflow.sql ./
COPY dist/ ./dist/
ENV PORT=8080 PYTHONDONTWRITEBYTECODE=1
CMD ["python", "server.py"]
