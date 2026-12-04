FROM python:3.13.4-slim-bookworm
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY run.py ./run.py
COPY static ./static
RUN python -m compileall -q src/vox_sentinel run.py
EXPOSE 8000
CMD ["python", "run.py", "--host", "0.0.0.0", "--demo", "--db", "/app/data/vox-sentinel.sqlite3"]
