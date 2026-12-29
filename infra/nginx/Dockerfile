# Build context: repository root.
FROM node:26.15.1-alpine AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ .
ARG VITE_API_BASE=/api
# The bundle check fails the build when the page would call a developer machine: the incident's root cause.
RUN VITE_API_BASE="$VITE_API_BASE" npm run build && npm run check-bundle

FROM nginxinc/nginx-unprivileged:1.31.7-alpine
USER root
# Base images lag behind Alpine's security fixes. curl is not needed at run time.
RUN apk upgrade --no-cache && apk del --no-cache curl
USER nginx
COPY infra/nginx/nginx.conf /etc/nginx/nginx.conf
COPY infra/nginx/metrics.js /etc/nginx/njs/metrics.js
COPY --from=build /src/dist /usr/share/nginx/html
# A broken edge configuration fails the build, not the deployment.
RUN nginx -t
