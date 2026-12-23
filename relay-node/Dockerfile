# GrabNova relay — Docker image (Hugging Face Spaces, Fly, Northflank, anywhere)
#
# The relay is one Node file plus the Worker's client ladder, so the image is
# tiny and has no build step:
#
#   docker build -f relay-node/Dockerfile -t grabnova-relay .
#   docker run -p 8080:8080 grabnova-relay
#
# Hugging Face Spaces (free, no card): create a Docker Space, point it at this
# repo, and set the Space's app port to 8080 - Spaces reads this Dockerfile.
FROM node:22-alpine

WORKDIR /app

# cloudflare-worker/worker.js is an ES module but has no package.json of its
# own; without this the image would try to load it as CommonJS.
COPY cloudflare-worker ./cloudflare-worker
RUN printf '{"type":"module"}\n' > /app/cloudflare-worker/package.json

COPY relay-node ./relay-node

ENV PORT=8080 \
    HOST=0.0.0.0 \
    NODE_ENV=production

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s \
  CMD wget -qO- http://127.0.0.1:8080/health >/dev/null || exit 1

CMD ["node", "relay-node/server.mjs"]
