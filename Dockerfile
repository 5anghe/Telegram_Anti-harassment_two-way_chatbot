FROM python:3.11-slim

LABEL org.opencontainers.image.source="https://github.com/5anghe/Telegram_Anti-harassment_two-way_chatbot"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY bot.py config.py LICENSE ./
COPY database/*.py ./database/
COPY handlers/*.py ./handlers/
COPY services/*.py ./services/
COPY utils/*.py ./utils/
COPY web/verify.html web/verify.js ./web/

CMD ["python", "bot.py"]
