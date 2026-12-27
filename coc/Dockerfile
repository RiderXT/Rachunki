FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /srv
COPY server.py collector.py eqplan.py stats.py icons.py armies.py village.py wiki.py thmax.json gamedata.json supercharge.json icons_ck.json armymeta.json ./
COPY web ./web
CMD ["python", "server.py"]
