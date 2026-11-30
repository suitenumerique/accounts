ARG FRONTEND_IMAGE=frontend-build-output

# Build stages run on the native build platform: the output is static files,
# so emulating Node under QEMU for other architectures is useless (and hangs).
FROM --platform=$BUILDPLATFORM node:22.23.5-alpine AS frontend-deps

# Upgrade system packages to install security updates
RUN apk update && \
  apk upgrade && \
  rm -rf /var/cache/apk/*

WORKDIR /home/frontend/

COPY ./src/frontend/package.json ./package.json
COPY ./src/frontend/yarn.lock ./yarn.lock
COPY ./src/frontend/apps/accounts/package.json ./apps/accounts/package.json

RUN yarn install --frozen-lockfile

COPY .dockerignore ./.dockerignore
COPY ./src/frontend/apps/accounts ./apps/accounts

### ---- Front-end builder image ----
FROM frontend-deps AS accounts

WORKDIR /home/frontend/apps/accounts

FROM frontend-deps AS accounts-dev

WORKDIR /home/frontend/apps/accounts

EXPOSE 9900

CMD [ "yarn", "dev"]

# Tilt will rebuild accounts target so, we dissociate accounts and accounts-builder
# to avoid rebuilding the app at every changes.
FROM accounts AS accounts-builder

WORKDIR /home/frontend/apps/accounts

ARG API_ORIGIN
ENV NEXT_PUBLIC_API_ORIGIN=${API_ORIGIN}

RUN yarn build

# Normalize output path to /app (matches the runtime-prod layout)
FROM scratch AS frontend-build-output
COPY --from=accounts-builder /home/frontend/apps/accounts/out /app

# When FRONTEND_IMAGE is set to an external image, BuildKit skips
# frontend-deps,accounts-builder, and frontend-build-output entirely
FROM ${FRONTEND_IMAGE} AS frontend-source

# ---- Front-end image ----
FROM nginx/nginx-unprivileged:1.31.10-alpine3.24 AS frontend-production

# Upgrade system packages to install security updates
USER root
RUN apk update && \
  apk upgrade && \
  rm -rf /var/cache/apk/*

# Un-privileged user running the application
ARG DOCKER_USER
USER ${DOCKER_USER}

COPY --from=frontend-source /app /app

COPY ./src/frontend/apps/accounts/conf/default.conf /etc/nginx/conf.d
COPY ./docker/files/usr/local/bin/entrypoint /usr/local/bin/entrypoint

ENTRYPOINT [ "/usr/local/bin/entrypoint" ]

CMD ["nginx", "-g", "daemon off;"]
