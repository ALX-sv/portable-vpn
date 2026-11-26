# Build official Caddy with the NaiveProxy forwardproxy fork.
# Pin the Caddy release and rebuild only for reviewed upgrades.
ARG CADDY_VERSION=2.11.9
FROM caddy:${CADDY_VERSION}-builder-alpine AS build
RUN xcaddy build \
    --with github.com/caddyserver/forwardproxy=github.com/klzgrad/forwardproxy@naive

FROM caddy:${CADDY_VERSION}-alpine
COPY --from=build /usr/bin/caddy /usr/bin/caddy
# Entrypoint/command inherited from official Caddy image.
