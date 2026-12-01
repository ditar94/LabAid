# Production image: builds the React frontend and serves it from the FastAPI backend.

FROM node:20-slim AS frontend
ARG VITE_APP_ENV=production
ARG RENDER_GIT_COMMIT=""
WORKDIR /app
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ .
RUN VITE_GIT_SHA="$RENDER_GIT_COMMIT" npm run build

FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN groupadd -r labaid && useradd -r -g labaid labaid
COPY backend/ .
COPY --from=frontend /app/dist /app/frontend_dist
RUN chown -R labaid:labaid /app
USER labaid
ENV FRONTEND_DIST_DIR=/app/frontend_dist
EXPOSE 10000
# Migrate and set up the DML-only app role as the owner, then drop the owner
# credentials from the environment so the server only holds DATABASE_URL.
CMD ["bash", "-c", "alembic upgrade head && python scripts/setup_app_role.py && unset DATABASE_URL_MIGRATE && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --workers 2"]
