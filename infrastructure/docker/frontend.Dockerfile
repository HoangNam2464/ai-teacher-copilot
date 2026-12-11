# ==============================================================================
# Stage 1: Vite Production Bundle Build
# ==============================================================================
FROM node:20-alpine AS build

WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci

COPY . .
ARG VITE_API_URL=/api
ENV VITE_API_URL=$VITE_API_URL
RUN npm run build

# ==============================================================================
# Stage 2: Hardened Non-Root Nginx Runtime (HTTP/HTTPS + Security Headers) [OPS-007]
# ==============================================================================
FROM nginx:1.27-alpine AS runtime

RUN apk add --no-cache openssl libcap && \
    setcap 'cap_net_bind_service=+ep' /usr/sbin/nginx && \
    apk del libcap && \
    mkdir -p /etc/nginx/ssl /var/cache/nginx /var/run/nginx && \
    chown -R nginx:nginx /etc/nginx/ssl /var/cache/nginx /var/run/nginx /usr/share/nginx/html /etc/nginx/conf.d && \
    sed -i 's|^pid .*|pid /tmp/nginx.pid;|' /etc/nginx/nginx.conf && \
    sed -i '/^user /d' /etc/nginx/nginx.conf

COPY --from=build --chown=nginx:nginx /app/dist /usr/share/nginx/html

# Default HTTP configuration (used by docker-compose.full.yml; overridden in prod by infrastructure/nginx/nginx.conf)
RUN cat <<'EOF' > /etc/nginx/conf.d/default.conf
server_tokens off;

server {
    listen 80;
    listen [::]:80;
    server_name _;
    client_max_body_size 50M;

    location = /healthz {
        access_log off;
        return 200 "OK\n";
    }

    location /api/ {
        proxy_pass http://backend:8080/api/;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 180s;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "DENY" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
    }

    location / {
        root /usr/share/nginx/html;
        index index.html;
        try_files $uri $uri/ /index.html;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "DENY" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
    }
}
EOF

RUN cat <<'EOF' > /usr/local/bin/atc-nginx-entrypoint.sh
#!/bin/sh
set -eu
if [ ! -f /etc/nginx/ssl/server.crt ] || [ ! -f /etc/nginx/ssl/server.key ]; then
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
        -keyout /etc/nginx/ssl/server.key \
        -out /etc/nginx/ssl/server.crt \
        -subj "/C=VN/ST=DaNang/L=DaNang/O=AI-Teacher-Copilot/OU=Production/CN=localhost" >/dev/null 2>&1
fi
exec nginx -g "daemon off;"
EOF
RUN chmod +x /usr/local/bin/atc-nginx-entrypoint.sh && chown nginx:nginx /etc/nginx/conf.d/default.conf

USER nginx

EXPOSE 80 443

HEALTHCHECK --interval=20s --timeout=5s --start-period=10s --retries=3 \
  CMD wget -qO- http://127.0.0.1:80/healthz || exit 1

ENTRYPOINT ["/usr/local/bin/atc-nginx-entrypoint.sh"]
