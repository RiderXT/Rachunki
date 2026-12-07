FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/srv
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends nginx-light && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY nginx-ha.conf .
ARG GIT_SHA=""
ENV GIT_SHA=$GIT_SHA
RUN date -u '+%Y-%m-%d %H:%M UTC' > /srv/build_time.txt
EXPOSE 8501
CMD ["python", "-m", "app.ha_start"]
