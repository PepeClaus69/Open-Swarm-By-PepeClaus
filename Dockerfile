FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY openswarm/ ./openswarm/

RUN python -m pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 swarm \
    && mkdir -p /var/lib/openswarm \
    && chown -R swarm:swarm /var/lib/openswarm /app

USER swarm

VOLUME ["/var/lib/openswarm"]
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8765/health', timeout=2).read()" || exit 1

CMD ["python", "-m", "openswarm", "serve", "--data-dir", "/var/lib/openswarm", "--host", "0.0.0.0", "--port", "8765"]
