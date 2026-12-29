# Image of the frontend, which is in its own repository. Build with a copy of that repository as the context:
#   docker build -f deployment/frontend/Dockerfile ../intranet-pravi
FROM node:22-alpine AS build
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
# Public key of the Cloudflare widget. It becomes part of the pages, so it must be known now.
ARG NEXT_PUBLIC_TURNSTILE_SITE_KEY=""
RUN npm run build && npm prune --omit=dev --no-audit --no-fund && rm -rf .next/cache

FROM node:22-alpine
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1
WORKDIR /app
COPY --from=build /app/package.json /app/next.config.ts ./
COPY --from=build /app/public public
COPY --from=build /app/node_modules node_modules
COPY --from=build --chown=node:node /app/.next .next
USER node
EXPOSE 3000
CMD ["node", "node_modules/next/dist/bin/next", "start", "-p", "3000"]
