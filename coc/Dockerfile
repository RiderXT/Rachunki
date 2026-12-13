FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /srv
COPY server.py collector.py stats.py ./
COPY web ./web
CMD ["python", "server.py"]
