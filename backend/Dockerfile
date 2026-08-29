FROM python:3.12-slim-bookworm

# libvips + openslide at the OS level. `pip install pyvips` alone is not enough —
# pyvips is a binding over the libvips C library, and openslide-python needs the
# openslide shared lib to read .svs/.ndpi/.mrxs. libvips-tools gives us the
# `vips` CLI so the healthcheck can assert the version.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libvips42 \
        libvips-tools \
        libopenslide0 \
        curl \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
