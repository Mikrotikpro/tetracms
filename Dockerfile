FROM python:3.13-slim AS site
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin site \
 && install -d -o site -g site /data/media /data/receipts /data/requests /data/videos/uploads /data/state /data/private /data/packages \
 && install -d /data/backups /data/locks
WORKDIR /app
COPY requirements.txt requirements-server.txt deploy/tested-versions.txt ./
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements-server.txt -c tested-versions.txt
COPY . .
# Values only for this step; the real ones come from .env when the site runs.
RUN SECRET_KEY=build DB_NAME=build ALLOWED_HOSTS=build python manage.py collectstatic --noinput
USER site
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--threads", "4", "--timeout", "60", "--max-requests", "2000", "--max-requests-jitter", "200", "--worker-tmp-dir", "/dev/shm", "--no-control-socket"]

FROM nginx:alpine AS nginx
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=site /app/staticfiles /srv/static
