# Stage 1: Build frontend
FROM node:20-bookworm-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm install --no-audit --no-fund
COPY frontend/ .
# Cache-bust: change this comment to force frontend rebuild → v2
ENV NODE_ENV=production
RUN npm run build

# Stage 2: Backend
FROM python:3.11-slim-bookworm
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg tesseract-ocr tesseract-ocr-eng tesseract-ocr-osd \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev \
    && grep -v -E '^(playwright|pytesseract|tiktokautouploader)' requirements.txt > requirements-prod.txt \
    && pip install --no-cache-dir -r requirements-prod.txt \
    && apt-get purge -y --auto-remove gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*

COPY app.py main.py project_manager.py telegram_bot.py debug_logger.py burn_quality_gate.py ./
COPY routers/ ./routers/
# Recipe registrations. The image copies named paths rather than the whole
# tree, so a directory that is committed but not listed here simply does not
# exist at runtime — which is how the control-plane capability endpoint
# shipped, deployed green, and answered an empty list.
COPY recipes/ ./recipes/
COPY providers/ ./providers/
COPY scraper/ ./scraper/
COPY services/ ./services/
# scripts/ is not optional: app.py's lifespan imports
# scripts.migrate_abn_assets (verify_voice_symlinks) before it starts the
# AgenticBuilderNews factory, and services/abn_factory.py imports it again
# inside start_factory(). Omitting scripts/ leaves that import raising
# ModuleNotFoundError at lifespan time, where `python -c "import app"` (the
# build smoke test) cannot see it because the import happens inside the
# lifespan function, and the factory is silently never started.
COPY scripts/ ./scripts/
COPY tools/ ./tools/
COPY fonts/ ./fonts/
COPY --from=frontend /app/frontend/dist ./frontend/dist

RUN mkdir -p output caption_output burn_output projects \
    && python -c "import app" \
    && python -c "import scripts.migrate_abn_assets; assert callable(scripts.migrate_abn_assets.verify_voice_symlinks)" \
    && python -c "from services.scrambler_feed_pull import start_feed_pull_scheduler; from services.scrambler_preflight import run_startup_preflight; from services.source_runtime_reconciliation import reconcile_railway_startup"

EXPOSE 8000
CMD ["python", "main.py"]
