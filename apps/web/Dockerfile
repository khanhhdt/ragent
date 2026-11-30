FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:alpine
ENV OIDC_PUBLIC_URL=http://localhost:8080 OIDC_BROWSER_ISSUER="" OIDC_BROWSER_CLIENT_ID=ragent-web NGINX_ENVSUBST_FILTER="^OIDC_(PUBLIC_URL|BROWSER_ISSUER|BROWSER_CLIENT_ID)$"
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist/ /usr/share/nginx/html
