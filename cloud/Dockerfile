FROM node:22-slim AS assets
WORKDIR /build
RUN npm install --no-audit --no-fund @novnc/novnc@1.5.0 esbuild@0.25.12 && echo "import RFB from '@novnc/novnc/lib/rfb.js'; export default RFB;" > client.js && ./node_modules/.bin/esbuild client.js --bundle --format=esm --outfile=rfb.js
FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends chromium xvfb x11vnc fonts-thai-tlwg fonts-liberation ca-certificates && rm -rf /var/lib/apt/lists/* && useradd -m ox
RUN pip install --no-cache-dir 'aiohttp>=3.12,<4' 'playwright>=1.55,<2'
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/* && install -d -m 1777 /tmp/.X11-unix && python -m playwright --version
WORKDIR /app
COPY . .
COPY --from=assets /build/rfb.js /app/rfb.js
USER ox
ENV DISPLAY=:99
CMD ["sh","start.sh"]
