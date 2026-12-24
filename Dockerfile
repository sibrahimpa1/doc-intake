FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY docintake docintake
COPY data data
COPY recordings recordings
RUN pip install --no-cache-dir -e ".[live]" && useradd --system --uid 10001 docket && mkdir /data && chown docket /data
USER docket
ENV DOCINTAKE_SERVICE=1 DOCINTAKE_DB=/data/docintake.db PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=15s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/ready', timeout=2)"]
CMD ["uvicorn", "docintake.api:service", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "20", "--no-server-header"]
