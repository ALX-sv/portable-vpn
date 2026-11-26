# Build the official mita source at a pinned release, not an unverified third-party image.
FROM golang:1.25-alpine AS build
RUN apk add --no-cache git ca-certificates
ARG MIERU_VERSION=v3.38.0
RUN git clone --depth 1 --branch "${MIERU_VERSION}" https://github.com/enfein/mieru.git /src
WORKDIR /src
ENV CGO_ENABLED=0
RUN go build -trimpath -ldflags='-s -w' -o /out/mita ./cmd/mita/mita.go

FROM alpine:3.22
RUN addgroup -S -g 10001 mita && adduser -S -u 10001 -G mita mita \
    && mkdir -p /etc/mita /var/lib/mita /var/run/mita \
    && chown -R mita:mita /etc/mita /var/lib/mita /var/run/mita
COPY --from=build /out/mita /usr/local/bin/mita
USER 10001:10001
ENV MITA_CONFIG_JSON_FILE=/etc/mita/server.json
ENTRYPOINT ["/usr/local/bin/mita", "run"]
