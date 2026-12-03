FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HF_DATASETS_OFFLINE=1 \
    TOKENIZERS_PARALLELISM=false \
    OMP_NUM_THREADS=2 \
    TORCH_NUM_THREADS=2

WORKDIR /app

# System packages needed for PostgreSQL client libs, OpenCV, and offline OCR runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    libpq5 \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt

# Install CPU-only PyTorch first so pip does not pull multi-GB CUDA wheels
RUN pip install --upgrade pip \
    && pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.2.0,<2.7.0" \
    && pip install -r /app/requirements.txt \
    && python -m spacy download en_core_web_sm

COPY schema.sql /app/schema.sql
COPY app /app/app
COPY intelligence /app/intelligence

RUN mkdir -p /app/storage /app/models

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
