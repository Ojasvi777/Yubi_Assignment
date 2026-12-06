# syntax=docker/dockerfile:1

FROM node:24.18.0-slim AS frontend-builder
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12.6-slim AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    PORTFOLIO_STATIC_DIR=/app/static

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY pyproject.toml ./
COPY src/ ./src/
COPY --from=frontend-builder /frontend/dist ./static

EXPOSE 8000
ENTRYPOINT ["python", "-m", "portfolio.run"]

FROM runtime AS test
COPY requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY tests/ ./tests/
ENTRYPOINT ["pytest"]
CMD ["-v"]
