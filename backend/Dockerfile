FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CHRONOGRAPH_DATABASE_URL=sqlite+aiosqlite:////data/chronograph.db \
    CHRONOGRAPH_AUTO_SEED=true

RUN mkdir -p /data

COPY pyproject.toml README.md LICENSE ./
COPY backend ./backend
COPY examples ./examples

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"

CMD ["uvicorn", "chronograph.main:app", "--host", "0.0.0.0", "--port", "8000"]
