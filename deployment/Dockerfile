# Build from the repository root: docker build -f deployment/Dockerfile .
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings.production

WORKDIR /app
COPY requirements.txt ./
COPY deployment/requirements.txt deployment/
RUN pip install --no-cache-dir -r deployment/requirements.txt

COPY manage.py ./
COPY config config
COPY apps apps
# Server files travel with the version they belong to; the deploy unpacks them.
COPY deployment deployment

RUN useradd --no-create-home --shell /usr/sbin/nologin app
USER app

EXPOSE 8000
# The log format leaves out query strings: the Google callback carries a sign-in code there.
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "4", \
     "--timeout", "60", "--worker-tmp-dir", "/dev/shm", \
     "--access-logfile", "-", "--access-logformat", "%(t)s %(m)s %(U)s %(s)s %(M)sms"]
