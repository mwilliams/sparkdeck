FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
      libusb-1.0-0 fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml ./
COPY sparkdeck ./sparkdeck
RUN pip install --no-cache-dir pillow websockets streamdeck pyusb
COPY ui ./ui
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "sparkdeck.daemon"]
