# JobRadar web — Next.js production image (multi-stage, standalone output).
#
# The build context is THIS folder:
#
#   docker build -t jobradar-web ./web
#
# ``BACKEND_URL`` is read at runtime by the BFF, so it is passed as an env var
# when the container runs, not baked at build time:
#
#   docker run --rm -p 3000:3000 \
#     -e BACKEND_URL="http://api:8000" \
#     -e COOKIE_SECURE=true \
#     jobradar-web

FROM node:22-slim AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM node:22-slim AS builder
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:22-slim AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
# ``output: "standalone"`` emits a self-contained server with only the
# node_modules it actually needs — no full dependency tree in the image.
COPY --from=builder --chown=node:node /app/.next/standalone ./
COPY --from=builder --chown=node:node /app/.next/static ./.next/static
USER node
EXPOSE 3000
# Docker sets HOSTNAME to the container id, which would make the standalone
# server bind to that hostname instead of all interfaces. Force 0.0.0.0 while
# keeping node as PID 1 (`exec`) for clean signal handling.
CMD ["sh", "-c", "HOSTNAME=0.0.0.0 exec node server.js"]
