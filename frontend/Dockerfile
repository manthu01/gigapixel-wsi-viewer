FROM node:22-slim

WORKDIR /app

# Dependencies are installed at build time; the source is bind-mounted at runtime
# so edits hot-reload. node_modules lives in an anonymous volume (see compose)
# so the host's platform doesn't clobber the container's.
COPY package.json package-lock.json* ./
RUN npm install

COPY . .

EXPOSE 5173

CMD ["npm", "run", "dev"]
