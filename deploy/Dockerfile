# ada-policy-service — pull-only MCP serving ADA policy.
FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN pip install --no-cache-dir .

# Policy is pinned at build time so a deployed image serves a known version.
# Verified at startup; the service refuses to start on a mismatch.
COPY policy/ ./policy/
ENV ADA_POLICY_DIR=/app/policy

# No write path exists, so the container needs no writable volume.
RUN useradd --create-home --shell /usr/sbin/nologin ada
USER ada

CMD ["python", "-m", "ada_policy_service.server"]
