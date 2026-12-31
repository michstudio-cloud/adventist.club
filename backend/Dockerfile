FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
EXPOSE 8000
# The live streams last 10 minutes: without a limit, a deploy would wait for them to end.
CMD ["sh","-c","uvicorn app.main:app --host 0.0.0.0 --port $PORT --timeout-graceful-shutdown 10"]
