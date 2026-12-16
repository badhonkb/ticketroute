FROM python:3.13-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TICKETROUTE_HOSTED_DEMO=1 \
    TICKET_DESK_DB=/tmp/ticketroute/seed.sqlite3

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY app.py helpdesk_predict.py ./
COPY models/ ./models/
COPY web/ ./web/

USER 10001
EXPOSE 10000
CMD ["sh", "-c", "exec python -m uvicorn app:app --host 0.0.0.0 --port \"${PORT:-10000}\""]
