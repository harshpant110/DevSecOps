FROM python:3.14.11-alpine AS base
# Base images lag behind Alpine's security fixes.
RUN apk upgrade --no-cache
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# Docker copies this folder into a new volume. It must be empty: two containers copying at once collide (first CI run).
RUN adduser -D -u 10001 app && rm -rf /media && install -d -o app /media
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
COPY alembic.ini .
COPY migrations migrations
COPY app app

FROM base AS test
COPY requirements-dev.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements-dev.txt
COPY tests tests
USER app

FROM base
# pip is only needed to install; without it the image has less to attack and less to scan.
RUN pip uninstall -y pip
USER app
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-server-header"]
