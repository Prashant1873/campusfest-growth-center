FROM python:3.11-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never \
    UV_NO_CACHE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

COPY campusfest/ campusfest/
COPY design/theme.css design/theme.css
COPY design/assets/fonts/ design/assets/fonts/
COPY ["Datasets-20261128T051026Z-1-001/Datasets-20261128T051026Z-1-001/Datasets/Attendee Dataset.xlsx", "Datasets-Attendee/Attendee Dataset.xlsx"]
COPY deploy.sh ./

CMD ["sh", "deploy.sh"]
