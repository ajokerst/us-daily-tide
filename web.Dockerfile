# The map site baked into Caddy. Tiles are mounted at /srv/data from the host (see docker-compose.yml).
FROM caddy:2-alpine
COPY Caddyfile /etc/caddy/Caddyfile
COPY site /srv
