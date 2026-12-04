FROM python:3.13.4-slim-bookworm@sha256:9ed09f78253eb4f029f3d99e07c064f138a6f1394932c3807b3d0738a674d33b
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY run.py ./run.py
COPY static ./static
RUN python -m compileall -q src/vox_sentinel run.py
EXPOSE 8000
CMD ["python", "run.py", "--host", "0.0.0.0", "--demo", "--db", "/app/data/vox-sentinel.sqlite3"]
