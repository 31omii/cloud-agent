FROM node:24-bookworm-slim AS frontend
WORKDIR /web
COPY apps/web/package*.json ./
RUN npm ci --ignore-scripts
COPY apps/web/tsconfig.json apps/web/vite.config.js ./
COPY apps/web/src src
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CLOUD_AGENT_DATA_DIR=/data
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 agent && useradd --uid 10001 --gid agent --no-create-home agent \
    && install -d -m 0700 -o agent -g agent /data
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt && python -m pip check
COPY manage.py .
COPY apps/server apps/server
COPY apps/__init__.py apps/__init__.py
COPY apps/web/templates apps/web/templates
COPY apps/web/static apps/web/static
COPY --from=frontend /web/static/dist apps/web/static/dist
COPY packages packages
USER 10001:10001
EXPOSE 8000
CMD ["python","-m","uvicorn","apps.server.asgi:application","--host","0.0.0.0","--port","8000","--lifespan","off","--no-access-log","--no-server-header","--ws-max-size","65536"]
