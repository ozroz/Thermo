# Logger image.
#
# On the Pi this is built as armhf (linux/arm/v7) so libusbtc08 (armhf-only)
# works; it runs natively on the Pi 5 via AArch32 EL0 compat (no QEMU).
# On the Mac (fake mode) override BASE_IMAGE with a native arm64 python so the
# whole pipeline runs without armhf/QEMU. See docker-compose.mac.yml.
ARG BASE_IMAGE=arm32v7/python:3.11-slim-bookworm
FROM ${BASE_IMAGE}

WORKDIR /app

# libusb runtime is needed by the TC-08 driver.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libusb-1.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Install the Pico armhf .deb if vendored (provides libusbtc08 under
# /opt/picoscope/lib). Skipped cleanly when absent so fake-mode builds work.
COPY vendor/ /tmp/vendor/
RUN set -eux; \
    if ls /tmp/vendor/*.deb >/dev/null 2>&1; then \
        apt-get update; \
        apt-get install -y --no-install-recommends /tmp/vendor/*.deb; \
        rm -rf /var/lib/apt/lists/*; \
    else \
        echo "WARNING: no libusbtc08 .deb in vendor/ - real driver unavailable (fake mode only)"; \
    fi; \
    rm -rf /tmp/vendor

# The TC-08 shared library lives here once the .deb is installed.
ENV LD_LIBRARY_PATH=/opt/picoscope/lib
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

CMD ["python", "-m", "app.main"]
