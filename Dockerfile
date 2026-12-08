# Synthetic-data demo: React UI + FastAPI + SQLite in one container.
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY api/requirements.txt api/requirements.txt
RUN pip install --no-cache-dir fastapi "uvicorn[standard]" "anthropic>=2.18"
COPY cabinet_agent.py demo_snapshot.json ./
COPY api/ api/
COPY --from=web /web/dist web/dist
# Public demo defaults: rules-only drafting, run state in /data (wiped on redeploy on free hosts).
ENV CABINET_DEMO=1 \
    CABINET_DRAFTER=rules \
    CABINET_DB=/data/planner.db \
    PORT=8000
RUN mkdir -p /data
EXPOSE 8000
CMD ["sh", "-c", "uvicorn api.main:app --host 0.0.0.0 --port ${PORT}"]
