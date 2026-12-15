FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 CI_DATA_DIR=/var/data CI_REQUIRE_AUTH=true CI_COOKIE_SECURE=true
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ci_studio ./ci_studio
COPY examples ./examples
RUN mkdir -p /var/data
EXPOSE 10000
CMD ["sh", "-c", "exec uvicorn ci_studio.app:app --host 0.0.0.0 --port ${PORT:-10000} --workers 1 --proxy-headers"]
