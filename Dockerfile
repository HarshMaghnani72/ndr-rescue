FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV PORT=8000 DB_PATH=/data/ndr_rescue.db
CMD ["sh","-c","uvicorn app.main:app_factory --factory --host 0.0.0.0 --port ${PORT}"]
