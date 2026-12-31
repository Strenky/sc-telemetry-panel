FROM python:3.12-slim

WORKDIR /app
COPY bridge/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY bridge/server.py /app/server.py
COPY bridge/gamelog.py /app/gamelog.py
COPY bridge/gen /app/gen
COPY panel/index.html /app/index.html
COPY panel/map.html /app/map.html
COPY panel/data/places.json /app/data/places.json
COPY panel/theme.css /app/theme.css
COPY panel/vendor/leaflet/leaflet.js /app/vendor/leaflet/leaflet.js
COPY panel/vendor/leaflet/leaflet.css /app/vendor/leaflet/leaflet.css
# Leaflet's own licence travels with its code (not served).
COPY panel/vendor/leaflet/LICENSE /app/vendor/leaflet/LICENSE

EXPOSE 8420
CMD ["python3", "/app/server.py"]
