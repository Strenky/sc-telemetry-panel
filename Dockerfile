FROM python:3.12-slim

WORKDIR /app
COPY bridge/server.py /app/server.py
COPY panel/index.html /app/index.html

EXPOSE 8420
CMD ["python3", "/app/server.py"]
