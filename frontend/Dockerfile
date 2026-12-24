FROM node:24.19.0-bookworm-slim AS build
WORKDIR /web
ENV NG_CLI_ANALYTICS=false
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:stable-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist/crypto-web/browser /usr/share/nginx/html
EXPOSE 80
