# --- Taro H5 ---
FROM node:20-slim AS h5-build

WORKDIR /app
COPY package.json package-lock.json .npmrc ./
RUN npm ci
COPY . .

# H5 默认使用同源 /api，由 nginx 反代到 api 容器。
ARG TARO_APP_API_BASE=""
ENV TARO_APP_API_BASE=$TARO_APP_API_BASE
RUN npm run build:h5

# --- 管理端 SPA ---
FROM node:20-slim AS local-build

WORKDIR /app
RUN corepack enable && corepack prepare yarn@1.22.22 --activate
COPY local-app/package.json local-app/yarn.lock ./
RUN yarn install --frozen-lockfile
COPY local-app/ ./
RUN yarn build

# --- nginx ---
FROM nginx:1.27-alpine

COPY --from=h5-build /app/dist/h5 /usr/share/nginx/html
COPY --from=local-build /app/dist /usr/share/nginx/html/local-app
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80
