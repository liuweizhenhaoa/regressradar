FROM node:24-bookworm-slim AS assets
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --omit=dev
COPY web/package.json web/package-lock.json ./web/
RUN npm --prefix web ci
COPY web ./web
RUN npm --prefix web run build

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 RADAR_MODE=standalone RADAR_HOST=0.0.0.0 RADAR_DATA_DIR=/data PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && python -m playwright install --with-deps chromium && groupadd --gid 10001 radar && useradd --uid 10001 --gid radar --create-home radar && mkdir -p /data && chown radar:radar /data
COPY --from=assets /usr/local/bin/node /usr/local/bin/node
COPY --from=assets /build/node_modules ./node_modules
COPY --from=assets /build/web/dist ./web/dist
COPY backend ./backend
COPY examples ./examples
COPY scripts ./scripts
USER radar
EXPOSE 8765
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=2)"
CMD ["python", "-m", "uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8765"]
