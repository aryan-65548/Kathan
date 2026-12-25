# Builds the React pages, then serves them and the API from one image.
FROM node:24-slim AS pages
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS app
# ffmpeg converts the recordings.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/app/data
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY --from=pages /build/dist /app/frontend/dist
# The app does not need to run as root. A new volume copies this folder's owner.
RUN useradd --create-home kathan && mkdir /app/data && chown kathan /app/data
USER kathan
EXPOSE 8000
# One process only: it keeps the locks that stop an answer from being saved twice.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]

# The last stage is the default, and Render uses it: everything in one container.
FROM app AS all-in-one
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends redis-server \
    && rm -rf /var/lib/apt/lists/*
COPY backend/start-all.sh /usr/local/bin/start-all
CMD ["start-all"]
