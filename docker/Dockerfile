# syntax=docker/dockerfile:1
# OpenSPP Docker - Optimized Multi-Stage Build
# Based on Odoo 19.0 (OCB) with OpenSPP modules
#
# Build: docker build -f docker/Dockerfile -t openspp .
# Build with dev tools: docker build --build-arg INSTALL_DEV=1 -f docker/Dockerfile -t openspp:dev .

ARG PYTHON_BASE=python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

# =============================================================================
# Stage 1: Builder - Install all Python packages with build dependencies
# =============================================================================
FROM ${PYTHON_BASE} AS builder

ARG ODOO_SOURCE=OCA/OCB
ARG ODOO_VERSION=19.0
# Keep the downloaded requirements and Odoo source on the same immutable
# revision. ODOO_VERSION remains the runtime series exposed by the image.
ARG ODOO_REF=2b969aa3f4a77dedc0079d875c6dc3af56140658

# Install ALL build dependencies once
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        build-essential \
        curl \
        git \
        libcairo2-dev \
        libffi-dev \
        libfreetype6-dev \
        libfribidi-dev \
        libgeos-dev \
        libghc-zlib-dev \
        libharfbuzz-dev \
        libjpeg-dev \
        liblcms2-dev \
        libldap2-dev \
        libopenjp2-7-dev \
        libpq-dev \
        libproj-dev \
        libsasl2-dev \
        libssl-dev \
        libtiff5-dev \
        libwebp-dev \
        libxml2-dev \
        libxslt-dev \
        tcl-dev \
        tk-dev \
        zlib1g-dev

# Create virtual environment for cleaner copying
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy uv from an immutable, multi-architecture official image.
COPY --from=ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 \
    /uv /uvx /opt/venv/bin/

# Stage the local requirements files
COPY requirements.txt /tmp/manifest-requirements.txt
COPY docker/requirements.txt /tmp/openspp-requirements.txt

# Download the remote file and install everything in one go
# Use BuildKit cache mount for uv's download cache (persists between builds)
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    --mount=type=cache,target=/tmp/downloads,sharing=locked \
    set -eux; \
    ODOO_REQS="/tmp/downloads/odoo-${ODOO_REF}-requirements.txt"; \
    if [ ! -s "$ODOO_REQS" ]; then \
        rm -f "$ODOO_REQS"; \
        curl -sSL -o "$ODOO_REQS" \
            "https://raw.githubusercontent.com/${ODOO_SOURCE}/${ODOO_REF}/requirements.txt"; \
    fi; \
    uv pip install \
    --override /tmp/openspp-requirements.txt \
    -r "$ODOO_REQS" \
    -r /tmp/manifest-requirements.txt \
    -r /tmp/openspp-requirements.txt

# Download and install Odoo (cache the tarball to avoid re-downloading)
# --no-deps: Odoo's runtime dependencies are already installed above from its
# requirements.txt, which carries the correct per-Python-version pins. Odoo's
# setup.py additionally declares an unpinned PyPDF2; resolving it installs
# legacy PyPDF2 3.x, which odoo.tools.pdf then selects over pypdf and which
# crashes multi-record PDF printing (OP#1168).
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    --mount=type=cache,target=/tmp/downloads,sharing=locked \
    set -eux; \
    ODOO_TARBALL="/tmp/downloads/odoo-${ODOO_REF}.tar.gz"; \
    if [ ! -f "$ODOO_TARBALL" ] || ! gzip -t "$ODOO_TARBALL" 2>/dev/null; then \
        rm -f "$ODOO_TARBALL"; \
        curl -sSL -o "$ODOO_TARBALL" \
            "https://github.com/${ODOO_SOURCE}/archive/${ODOO_REF}.tar.gz"; \
    fi; \
    mkdir -p /opt/odoo; \
    tar -xzf "$ODOO_TARBALL" -C /opt/odoo --strip-components=1; \
    mv /opt/odoo /opt/odoo-src; \
    mkdir -p /opt/odoo; \
    mv /opt/odoo-src /opt/odoo/odoo; \
    uv pip install --no-deps -e /opt/odoo/odoo

# Third-party addon refs. Each takes a branch or a commit sha, so a deployment
# can pin an exact commit instead of tracking a moving branch. A tag name is not
# accepted (it resolves under refs/tags, which this does not build) - pass the
# commit sha the tag points at:
# docker build --build-arg OCA_SERVER_UX_REF=<sha> ...
# Declared here rather than at the top of the stage so that changing a ref
# only invalidates the download layer below.
ARG OCA_SERVER_UX_REF=25dd9618a3c36ffd06cfc1f84ffd43e97bec7249
ARG OCA_SERVER_TOOLS_REF=644fc31fabbd9ad5e1ca098a9f8c561c9604d24a
ARG ODOO_JOB_WORKER_REF=d71e6de09adf96ea45f1ce8491bb01ee23339b26
ARG OCA_SERVER_BACKEND_REF=e5cfe99559714192a2e5847d4b3c38a5f830a511
ARG OCA_REST_FRAMEWORK_REF=71764000036fdbd7f123913312e43ab9b4af3c89
ARG MUK_IT_REF=5432765511b6823d66330d07f1cd393d2a82a6f5

# Download OCA dependencies in builder (cache tarballs to avoid re-downloading)
RUN --mount=type=cache,target=/tmp/downloads,sharing=locked \
    set -eux; \
    download_module() { \
        local repo=$1; \
        local dest=$2; \
        local ref=${3:-19.0}; \
        local tarball="/tmp/downloads/${dest}-${ref}.tar.gz"; \
        local url="https://github.com/${repo}/archive/refs/heads/${ref}.tar.gz"; \
        # A commit sha sits under no ref namespace: GitHub serves it from
        # /archive/<sha>.tar.gz and 404s on /archive/refs/heads/<sha>.tar.gz.
        # 7+ hex digits is a sha (short or full); anything else is a branch.
        case "$ref" in \
            *[!0-9a-fA-F]*) ;; \
            ???????*) url="https://github.com/${repo}/archive/${ref}.tar.gz";; \
        esac; \
        if [ ! -f "$tarball" ] || ! gzip -t "$tarball" 2>/dev/null; then \
            rm -f "$tarball"; \
            # -f so a bad ref fails here with the 404, not later in tar with
            # "not in gzip format" over a 14-byte error body.
            curl -fsSL -o "$tarball" "$url"; \
        fi; \
        mkdir -p /opt/extra-addons/${dest}; \
        tar -xzf "$tarball" -C /opt/extra-addons/${dest} --strip-components=1; \
    }; \
    download_module "OCA/server-ux" "server-ux" "${OCA_SERVER_UX_REF}"; \
    download_module "OCA/server-tools" "server-tools" "${OCA_SERVER_TOOLS_REF}"; \
    download_module "OpenSPP/odoo-job-worker" "odoo-job-worker" "${ODOO_JOB_WORKER_REF}"; \
    download_module "OCA/server-backend" "server-backend" "${OCA_SERVER_BACKEND_REF}"; \
    download_module "OCA/rest-framework" "rest-framework" "${OCA_REST_FRAMEWORK_REF}"; \
    download_module "muk-it/odoo-modules" "muk-it" "${MUK_IT_REF}"

# Precompile Python files (ignore errors from Python 2 syntax in some packages)
RUN python -m compileall -q /opt/venv/lib/ || true

# =============================================================================
# Stage 2: Runtime - Minimal image with only runtime dependencies
# =============================================================================
FROM ${PYTHON_BASE} AS runtime

ARG TARGETARCH
ARG WKHTMLTOPDF_VERSION=0.12.6.1
ARG WKHTMLTOPDF_AMD64_CHECKSUM='98ba0d157b50d36f23bd0dedf4c0aa28c7b0c50fcdcdc54aa5b6bbba81a3941d'
ARG WKHTMLTOPDF_ARM64_CHECKSUM='b6606157b27c13e044d0abbe670301f88de4e1782afca4f9c06a5817f3e03a9c'
ARG ODOO_VERSION=19.0
ARG UID=1000
ARG GID=1000
ARG PG_VERSION=18

EXPOSE 8069 8072

# Environment variables
ENV ODOO_VERSION="${ODOO_VERSION}" \
    ODOO_RC=/etc/odoo/odoo.conf \
    LC_ALL=C.UTF-8 \
    LANG=C.UTF-8 \
    PATH="/opt/venv/bin:/home/odoo/.local/bin:$PATH" \
    VIRTUAL_ENV=/opt/venv \
    PYTHONUNBUFFERED=1 \
    DB_FILTER=.* \
    LIST_DB=false \
    UNACCENT=true \
    PROXY_MODE=true \
    WITHOUT_DEMO=all

# Install runtime dependencies only (no build tools!)
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        # System utilities
        curl \
        ca-certificates \
        gnupg2 \
        gettext-base \
        # Fonts for PDF generation (including wkhtmltopdf dependencies)
        fontconfig \
        fonts-liberation2 \
        fonts-dejavu-core \
        fonts-freefont-ttf \
        xfonts-75dpi \
        xfonts-base \
        # Runtime libraries (no -dev packages!)
        libcairo2 \
        libfreetype6 \
        libfribidi0 \
        libgeos-c1v5 \
        libjpeg62-turbo \
        liblcms2-2 \
        libldap-2.5-0 \
        libopenjp2-7 \
        libpq5 \
        libproj25 \
        libsasl2-2 \
        libtiff6 \
        libwebp7 \
        libxml2 \
        libxslt1.1 \
        proj-data \
        proj-bin \
    ; \
    # Install PostgreSQL client
    echo 'deb https://apt.postgresql.org/pub/repos/apt/ bookworm-pgdg main' > /etc/apt/sources.list.d/postgresql.list; \
    curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc | gpg --dearmor -o /etc/apt/trusted.gpg.d/postgresql.gpg; \
    apt-get update; \
    apt-get install -y --no-install-recommends postgresql-client-${PG_VERSION}; \
    # Patch OpenSSL to fix CVE-2025-15467 and CVE-2025-69419 (RCE)
    apt-get upgrade -y libssl3 openssl

# Install wkhtmltopdf (cache the download)
RUN --mount=type=cache,target=/tmp/downloads,sharing=locked \
    set -eux; \
    # wkhtmltopdf
    if [ "$TARGETARCH" = "arm64" ]; then \
        WKHTMLTOPDF_CHECKSUM=$WKHTMLTOPDF_ARM64_CHECKSUM; \
    elif [ "$TARGETARCH" = "amd64" ]; then \
        WKHTMLTOPDF_CHECKSUM=$WKHTMLTOPDF_AMD64_CHECKSUM; \
    else \
        echo "Unsupported architecture: $TARGETARCH" >&2; \
        exit 1; \
    fi; \
    WKHTMLTOPDF_DEB="/tmp/downloads/wkhtmltox_${WKHTMLTOPDF_VERSION}_${TARGETARCH}.deb"; \
    if [ ! -f "$WKHTMLTOPDF_DEB" ] || ! echo "${WKHTMLTOPDF_CHECKSUM} ${WKHTMLTOPDF_DEB}" | sha256sum -c - >/dev/null 2>&1; then \
        rm -f "$WKHTMLTOPDF_DEB"; \
        curl -sSL -o "$WKHTMLTOPDF_DEB" \
            "https://github.com/wkhtmltopdf/packaging/releases/download/${WKHTMLTOPDF_VERSION}-3/wkhtmltox_${WKHTMLTOPDF_VERSION}-3.bookworm_${TARGETARCH}.deb"; \
        echo "${WKHTMLTOPDF_CHECKSUM} ${WKHTMLTOPDF_DEB}" | sha256sum -c -; \
    fi; \
    apt-get install -y --no-install-recommends "$WKHTMLTOPDF_DEB"

# Create odoo user and directories
RUN set -eux; \
    groupadd -g ${GID} odoo; \
    useradd -l -m -d /home/odoo -s /bin/bash -u ${UID} -g ${GID} odoo; \
    mkdir -p /var/lib/odoo /mnt/extra-addons /etc/odoo; \
    chown -R odoo:odoo /var/lib/odoo /mnt/extra-addons /etc/odoo

# Copy virtual environment from builder (includes all pip packages)
COPY --from=builder /opt/venv /opt/venv

# Package installation belongs in the builder. Do not ship package managers or
# their vendored dependency copies in the production runtime.
RUN set -eux; \
    rm -r \
        /usr/local/lib/python3.13/ensurepip \
        /usr/local/lib/python3.13/site-packages/pip \
        /usr/local/lib/python3.13/site-packages/pip-26.2.2.dist-info \
        /opt/venv/lib/python3.13/site-packages/pip \
        /opt/venv/lib/python3.13/site-packages/pip-26.2.2.dist-info; \
    rm -f \
        /usr/local/bin/pip \
        /usr/local/bin/pip3 \
        /usr/local/bin/pip3.13 \
        /opt/venv/bin/pip \
        /opt/venv/bin/pip3 \
        /opt/venv/bin/pip3.13 \
        /opt/venv/bin/uv \
        /opt/venv/bin/uvx

# Copy Odoo installation from builder
COPY --from=builder /opt/odoo /opt/odoo

# Copy OCA dependencies from builder
COPY --from=builder --chown=odoo:odoo /opt/extra-addons /mnt/extra-addons

# Configuration files
COPY docker/odoo.conf.template /etc/odoo/odoo.conf.template
COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh; \
    chown odoo:odoo /etc/odoo/odoo.conf.template /entrypoint.sh

# Final configuration
WORKDIR /var/lib/odoo
VOLUME ["/var/lib/odoo"]
USER odoo

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=120s --retries=5 \
    CMD curl -f http://localhost:8069/web/health || exit 1

ENTRYPOINT ["/entrypoint.sh"]
CMD ["odoo"]

# =============================================================================
# Stage 3: Dev - For local development (openspp via volume mount)
# =============================================================================
# Use this target for dev/test: code comes from volume mount, always fresh
FROM runtime AS dev
# OpenSPP modules come from volume mount - NOT copied into image
# This ensures dev/test always use live code from the host
# All other setup (OCA deps, config, user) inherited from runtime stage

# =============================================================================
# Stage 4: Production - Standalone image with all code baked in
# =============================================================================
# Use this target for CI/production: fully self-contained image
FROM runtime AS production
# Need root to copy files, then switch back to odoo
USER root
COPY --chown=odoo:odoo . /mnt/extra-addons/openspp
USER odoo
