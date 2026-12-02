# Render web service image. Build from the repository root:
#   docker build -f render/Dockerfile -t cloudsync-render .
# Render.com sets this service's build context to the repository root
# and this file as the Dockerfile. It does not use docker-compose.yml.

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

COPY portal/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt gunicorn \
    && rm /tmp/requirements.txt

# Application source only. portal/data (the local database) is never copied into the image.
COPY portal/*.py /app/
COPY portal/engine/ /app/engine/
COPY portal/static/ /app/static/
COPY portal/templates/ /app/templates/
RUN mkdir -p /var/data && chown -R app:app /app /var/data

COPY render/entrypoint.sh /entrypoint.sh
RUN chmod 755 /entrypoint.sh

ENV HOME=/home/app \
    HOST=0.0.0.0 \
    PORTAL_DB=/var/data/portal.db \
    PYTHONUNBUFFERED=1 \
    PATH="/usr/local/bin:${PATH}" \
    TF_PLUGIN_CACHE_DIR=/opt/tf-plugin-cache

EXPOSE 10000

ENTRYPOINT ["/entrypoint.sh"]
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-10000} --workers 1 --threads 8 --timeout 300 --graceful-timeout 30 --access-logfile - --error-logfile - run:app"]
