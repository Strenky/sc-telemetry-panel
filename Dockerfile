FROM python:3.12-slim

WORKDIR /app
COPY bridge/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY bridge/server.py /app/server.py
COPY bridge/gen /app/gen
COPY panel/index.html /app/index.html

EXPOSE 8420
CMD ["python3", "/app/server.py"]
