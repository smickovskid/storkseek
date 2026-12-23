# Frontend: web/ builds into src/storkseek/web (copied into the app stage below)
# static files, so it runs on the build machine's platform even in an arm64 build
FROM --platform=$BUILDPLATFORM node:26.14.0-trixie-slim AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY web/ ./
RUN npm run build        # writes /build/src/storkseek/web

FROM python:3.12-slim-trixie AS app
# MCP Registry ownership check for the OCI package: must equal the server name registered there.
LABEL io.modelcontextprotocol.server.name="com.storkseek/storkseek-mcp"
ENV PYTHONUNBUFFERED=1 VIRTUAL_ENV=/home/app/venv PATH=/home/app/venv/bin:$PATH PYTHONPATH=/app/src UV_NO_CACHE=1
# Firefox's OS libraries: Playwright's Debian Firefox dependency list (registry nativeDeps), without the font
# packages `playwright install-deps` adds (~63 MB): Camoufox's fontconfig scans only its bundled fonts.
# xvfb (which brings Mesa's llvmpipe for WebGL) for the display, x11vnc for takeovers, procps for the reaper.
# Trixie's Mesa reports the (Mesa, llvmpipe) pair Camoufox records, so the canvas is not noised.
RUN apt-get update && apt-get install -y --no-install-recommends \
      libasound2 libatk1.0-0t64 libavcodec61 libcairo-gobject2 libcairo2 libdbus-1-3 libdbus-glib-1-2 \
      libfontconfig1 libfreetype6 libgdk-pixbuf-2.0-0 libglib2.0-0t64 libgtk-3-0t64 libharfbuzz0b libpango-1.0-0 \
      libpangocairo-1.0-0 libx11-6 libx11-xcb1 libxcb-shm0 libxcb1 libxcomposite1 libxcursor1 libxdamage1 \
      libxext6 libxfixes3 libxi6 libxrandr2 libxrender1 libxtst6 xvfb x11vnc procps \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -m -u 1000 app && mkdir -p /data/files /data/profile /app && chown -R app:app /data /app
USER app
# The browser and GeoIP data (~2.6 GB, most of the download) in their own layer, keyed only by the Camoufox version:
# a uv.lock or source change leaves it cached, so an image update does not re-download it. A throwaway env
# fetches; only ~/.cache/camoufox stays. CAMOUFOX must equal pyproject's pin (checked after the sync below).
# The identity is Linux, which reads fonts groups L LM LMW LW only (groups.json readBy.lin); M MW W (1.18 GB)
# are never read. Removed in this RUN, or the layer still holds them.
ARG CAMOUFOX=0.5.10b2
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.5,source=/uv,target=/bin/uv \
    UV_PYTHON_DOWNLOADS=never uv run --no-build --no-project --with "camoufox[geoip]==$CAMOUFOX" python -m camoufox fetch \
 && for g in M MW W; do rm -rf /home/app/.cache/camoufox/browsers/official/*/fonts/$g; done
# noVNC core for the takeover page (/live/{tab}): pinned release, checked against its sha256
RUN python -c "import hashlib, io, tarfile, urllib.request; \
url = 'https://github.com/novnc/noVNC/archive/refs/tags/v1.7.0.tar.gz'; data = urllib.request.urlopen(url).read(); \
assert hashlib.sha256(data).hexdigest() == 'b1003a11b6e6e8d8f7f5e5586daae7f8ca651d8aee0aa155ff9ac841c48f52c6'; \
t = tarfile.open(fileobj=io.BytesIO(data)); \
t.extractall('/tmp/nv', members=[m for m in t if m.name.split('/')[1:2] in (['core'], ['vendor'], ['LICENSE.txt'])], filter='data')" \
 && mkdir -p /app/novnc && mv /tmp/nv/noVNC-1.7.0/* /app/novnc/ && rm -rf /tmp/nv
# uv is mounted for this step only and keeps no cache (UV_NO_CACHE); the venv needs no pip
COPY --chown=app:app pyproject.toml uv.lock /app/
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.5,source=/uv,target=/bin/uv \
    python -m venv --without-pip /home/app/venv && cd /app && uv sync --frozen --no-build --no-dev --active --no-install-project \
 && test "$(python -c 'import importlib.metadata as m; print(m.version("camoufox"))')" = "$CAMOUFOX" \
 && python -m camoufox version
COPY --chown=app:app src /app/src
COPY --chown=app:app --from=web /build/src/storkseek/web /app/src/storkseek/web
WORKDIR /app
EXPOSE 8931
CMD ["python", "-m", "storkseek.app"]

# GPU hosts only: compose.gpu.yml builds this target. Xorg for headless="virtual-gpu", started through the
# setuid-root Xorg.wrap with the settings `python -m camoufox gpu-setup` prints. Any process in this container
# can then start a root X server: a security trade-off, so the default image below does not carry it.
FROM app AS gpu
USER root
RUN apt-get update && apt-get install -y --no-install-recommends xserver-xorg-core xserver-xorg-legacy \
 && rm -rf /var/lib/apt/lists/* \
 && printf 'allowed_users=anybody\nneeds_root_rights=yes\n' > /etc/X11/Xwrapper.config
USER app

# The default target (no --target) stays the app image, not gpu.
FROM app
