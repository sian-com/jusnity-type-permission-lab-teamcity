FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd -r appuser && useradd -r -g appuser -s /sbin/nologin appuser

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./
COPY public /srv/public
RUN mkdir -p /data

# 欠陥（層4）：appuser を用意しているのに切り替えず、root のまま動かしている
EXPOSE 8000
CMD ["uvicorn", "hub:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
