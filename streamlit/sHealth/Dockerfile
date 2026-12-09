FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3-tk \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir numpy==1.26.4 pydicom==2.4.4 scikit-learn==1.4.2

COPY . /app

ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "src.evaluate"]
