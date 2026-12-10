FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /srv
COPY server.py layout.py ./
COPY web ./web
CMD ["python", "server.py"]
