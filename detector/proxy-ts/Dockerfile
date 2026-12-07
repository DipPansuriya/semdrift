FROM node:22.21.1-bookworm-slim AS build
WORKDIR /app/detector/proxy-ts
COPY detector/proxy-ts/package*.json ./
RUN npm ci --ignore-scripts
COPY detector/proxy-ts/ ./
COPY benchmark/contracts/ /app/benchmark/contracts/
COPY benchmark/schema/ /app/benchmark/schema/
COPY benchmark/faults/ /app/benchmark/faults/
RUN npm test && npm prune --omit=dev --ignore-scripts

FROM node:22.21.1-bookworm-slim
ENV NODE_ENV=production
WORKDIR /app/detector/proxy-ts
COPY --from=build /app/detector/proxy-ts/dist/src/ dist/src/
COPY --from=build /app/detector/proxy-ts/node_modules/ node_modules/
COPY --from=build /app/benchmark/contracts/ /app/benchmark/contracts/
COPY --from=build /app/benchmark/schema/ /app/benchmark/schema/
RUN mkdir /data && chown node:node /data
USER node
EXPOSE 8080
CMD ["node", "dist/src/index.js"]
