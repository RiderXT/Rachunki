FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir tzdata
WORKDIR /srv
COPY server.py engine.py ha.py defaults.py ./
COPY web ./web
CMD ["python", "server.py"]
