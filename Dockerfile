FROM python:3.12-slim
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir "fastapi<0.130" uvicorn python-multipart pypdf
ENV DOCINTAKE_SERVICE=1 DOCINTAKE_DB=/data/docintake.db
EXPOSE 8000
CMD ["uvicorn", "docintake.api:service", "--host", "0.0.0.0", "--port", "8000"]
