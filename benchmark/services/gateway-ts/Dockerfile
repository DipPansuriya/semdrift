FROM node:22.21.1-bookworm-slim AS build
WORKDIR /app/services/gateway-ts
COPY services/gateway-ts/package*.json ./
RUN npm ci --ignore-scripts
COPY services/gateway-ts/ ./
COPY contracts/ /app/contracts/
RUN npm test && npm prune --omit=dev --ignore-scripts

FROM node:22.21.1-bookworm-slim
ENV NODE_ENV=production
WORKDIR /app/services/gateway-ts
COPY --from=build /app/services/gateway-ts/dist/src/ dist/src/
COPY --from=build /app/services/gateway-ts/node_modules/ node_modules/
COPY --from=build /app/contracts/ /app/contracts/
USER node
EXPOSE 8080
CMD ["node", "dist/src/index.js"]
