FROM python:3.12-slim-bookworm

ARG TERRAFORM_VERSION=1.10.5

RUN useradd --create-home --uid 1000 --shell /usr/sbin/nologin app \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl unzip \
    && curl -fsSL "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_amd64.zip" -o /tmp/terraform.zip \
    && unzip /tmp/terraform.zip -d /usr/local/bin \
    && chmod +x /usr/local/bin/terraform \
    && rm -f /tmp/terraform.zip \
    && mkdir -p /opt/tf-plugin-cache /tmp/tf-warmup \
    && printf '%s\n' \
         'terraform {' \
         '  required_providers {' \
         '    aws = { source = "hashicorp/aws" version = ">= 5.0" }' \
         '    random = { source = "hashicorp/random" version = ">= 3.5" }' \
         '  }' \
         '}' \
         'provider "aws" { region = "us-east-1" }' \
         > /tmp/tf-warmup/main.tf \
    && TF_PLUGIN_CACHE_DIR=/opt/tf-plugin-cache terraform -chdir=/tmp/tf-warmup init -backend=false -input=false -no-color \
    && rm -rf /tmp/tf-warmup \
    && chown -R app:app /opt/tf-plugin-cache \
    && apt-get purge -y curl unzip \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/* \
    && terraform version

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /app/data && chown -R app:app /app

USER app
ENV HOME=/home/app \
    HOST=0.0.0.0 \
    PORT=5080 \
    PORTAL_DB=/app/data/portal.db \
    PYTHONUNBUFFERED=1 \
    PATH="/usr/local/bin:${PATH}" \
    TF_PLUGIN_CACHE_DIR=/opt/tf-plugin-cache

EXPOSE 5080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5080/healthz')"

CMD ["python", "run.py"]
