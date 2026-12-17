FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && mkdir articles reports \
    && chown 10001:10001 articles reports

COPY main.py scraper.py sync.py gemini.py chat.py web.py system_prompt.txt ./
COPY static/ static/
USER 10001:10001
CMD ["python", "main.py"]
