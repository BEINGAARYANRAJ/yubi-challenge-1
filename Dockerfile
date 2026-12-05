FROM python:3.11.5-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY tests/ ./tests/
COPY sample_data/ ./sample_data/

RUN pip install --no-cache-dir --no-deps --no-build-isolation .

EXPOSE 8000

CMD ["sh", "-c", "python -m unittest discover -s tests -v && python -m bond_engine.cli --bench-count 1000 --workers 4"]
