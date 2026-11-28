# Production nginx: the built frontend bundle + the prod config, one image.
# Replaces the dev `frontend` (Vite) container. Build context is the repo root:
#   docker compose -f docker-compose.prod.yml build nginx
# (nginx/Dockerfile.dockerignore keeps the context to frontend/ + nginx/.)

# Stage 1 runs on the build machine's native arch: the output is static JS/CSS,
# so there's no point emulating arm64 for it on an amd64 laptop.
FROM --platform=$BUILDPLATFORM node:22-slim AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# tsc && vite build: a type error fails the image build, not the live site.
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx/nginx.prod.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
