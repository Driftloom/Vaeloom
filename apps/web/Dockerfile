FROM node:22-alpine AS builder

RUN apk add --no-cache libc6-compat

# Install the pinned pnpm directly so local and CI builds stay identical.
# The version must stay in step with the one CI uses so both resolve the
# committed lockfile identically.
RUN npm install -g pnpm@9.12.0

WORKDIR /app

COPY .npmrc pnpm-lock.yaml pnpm-workspace.yaml package.json ./
COPY apps/web/package.json apps/web/next.config.js apps/web/tsconfig.json ./apps/web/
COPY packages/shared-types packages/shared-types/
COPY packages/ui-kit packages/ui-kit/
COPY packages/tsconfig packages/tsconfig/
COPY packages/eslint-config packages/eslint-config/

RUN pnpm install --frozen-lockfile --filter @vaeloom/web... --filter @vaeloom/ui-kit

COPY apps/web/ ./apps/web/

ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
# next.config.js gates `output: 'standalone'` on `process.env.CI === 'true'`.
# Without this, the builder never emits .next/standalone and the
# `COPY --from=builder .../.next/standalone` below fails. Setting it here makes
# the image build identically on CI and on a developer machine.
ENV CI=true
ENV NODE_OPTIONS="--max-old-space-size=4096"
# Next.js inlines NEXT_PUBLIC_* at build time; forward the public Sentry DSN
# (public by design, not a secret) into the client bundle.
ARG NEXT_PUBLIC_SENTRY_DSN=
ENV NEXT_PUBLIC_SENTRY_DSN=$NEXT_PUBLIC_SENTRY_DSN

RUN cd apps/web && pnpm next build --no-lint

FROM node:22-alpine AS runner

# Patch base OS packages and strip bundled package managers not needed to run
# the standalone Next.js server (`node apps/web/server.js`).
RUN apk upgrade --no-cache \
 && apk add --no-cache libc6-compat \
 && rm -rf /usr/local/lib/node_modules/npm \
           /usr/local/lib/node_modules/corepack \
           /usr/local/bin/npm \
           /usr/local/bin/npx \
           /usr/local/bin/corepack

RUN addgroup --system --gid 1001 nodejs
RUN adduser --system --uid 1001 nextjs

WORKDIR /app

COPY --from=builder /app/apps/web/public ./apps/web/public
COPY --from=builder /app/apps/web/.next/standalone ./
COPY --from=builder /app/apps/web/.next/static ./apps/web/.next/static

USER nextjs

ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
ENV PORT=3000
# The standalone server binds to $HOSTNAME; Docker sets it to the container
# hostname, so without this it is unreachable via localhost (healthcheck).
ENV HOSTNAME=0.0.0.0

EXPOSE 3000

CMD ["node", "apps/web/server.js"]
