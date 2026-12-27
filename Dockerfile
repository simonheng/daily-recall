FROM python:3.12-slim

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    DATABASE_URL=sqlite:////data/daily_recall.db

# The app runs as this user. A new volume on /data gets the same owner.
RUN useradd --uid 1000 app && install -d -o app -g app /data

# The dependencies come first, so that a change in the code does not install them again.
COPY pyproject.toml uv.lock ./
RUN --mount=from=ghcr.io/astral-sh/uv:0.13,source=/uv,target=/bin/uv \
    UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --no-cache

COPY quiz quiz
COPY scripts scripts

USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/', timeout=4)"]

# One process: cards are made in a thread of it, and a second process would take them for interrupted.
CMD ["uvicorn", "quiz.web.app:app", "--host", "0.0.0.0", "--port", "8000"]
