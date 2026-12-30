FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_ENV=production \
    PORT=8000

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt "psycopg[binary]>=3.1,<4.0"

COPY civiclens ./civiclens
COPY migrations ./migrations
COPY gunicorn.conf.py wsgi.py run.py ./

RUN addgroup --system civiclens && adduser --system --ingroup civiclens civiclens \
    && mkdir -p /app/instance/uploads /data/uploads \
    && chown -R civiclens:civiclens /app /data

USER civiclens

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:' + __import__('os').environ.get('PORT', '8000') + '/health', timeout=3)"

CMD ["gunicorn", "--config", "gunicorn.conf.py", "wsgi:app"]
