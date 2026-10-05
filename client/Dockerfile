# Stage 1: Dependencies
FROM node:20.16.0-alpine AS deps
WORKDIR /app

# Install dependencies needed for native modules
RUN apk add --no-cache libc6-compat

# Install pnpm directly with npm instead of corepack
RUN npm install -g pnpm@9.14.2

# Copy package files
COPY package.json pnpm-lock.yaml ./

# Install dependencies with cache mount for faster builds
RUN --mount=type=cache,id=pnpm,target=/pnpm/store pnpm install --frozen-lockfile

# Stage 2: Build the application
FROM node:20.16.0-alpine AS builder
WORKDIR /app

# Install pnpm directly with npm instead of corepack
RUN npm install -g pnpm@9.14.2

# Define build arguments for environment variables
ARG NEXT_PUBLIC_API_URL
ARG NEXT_PUBLIC_WEBSOCKET_URL
ARG NEXT_PUBLIC_MAX_UPLOAD_ROWS
ARG NEXT_PUBLIC_MIN_UPLOAD_ROWS
ARG NEXT_PUBLIC_MAX_UPLOAD_FILES
ARG NEXT_PUBLIC_MIN_UPLOAD_FILES
ARG NEXT_PUBLIC_OCR_PARSING
ARG NEXT_PUBLIC_LATENTLAB_APP=platform
ARG NEXT_PUBLIC_LATENTLAB_SURFACE=web
ARG NEXT_PUBLIC_FILESCAPE_DMG_URL
ARG NEXT_PUBLIC_LATENTLAB_ENGINE_URL

# Set build-time environment variables from ARGs. NEXT_PUBLIC_* vars are
# inlined into the static bundle at `pnpm run build` below, so they MUST
# be present here — not just in the runner stage. NEXT_PUBLIC_OCR_PARSING
# in particular gates the folder-upload extension allowlist
# (allowedUploadExtensions in client/src/constants): without it the client
# silently falls back to {.pdf,.txt} and excludes everything else.
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_WEBSOCKET_URL=$NEXT_PUBLIC_WEBSOCKET_URL
ENV NEXT_PUBLIC_MAX_UPLOAD_ROWS=$NEXT_PUBLIC_MAX_UPLOAD_ROWS
ENV NEXT_PUBLIC_MIN_UPLOAD_ROWS=$NEXT_PUBLIC_MIN_UPLOAD_ROWS
ENV NEXT_PUBLIC_MAX_UPLOAD_FILES=$NEXT_PUBLIC_MAX_UPLOAD_FILES
ENV NEXT_PUBLIC_MIN_UPLOAD_FILES=$NEXT_PUBLIC_MIN_UPLOAD_FILES
ENV NEXT_PUBLIC_OCR_PARSING=$NEXT_PUBLIC_OCR_PARSING
# Branded app this image is (ADR-074): platform | mirror | filescape.
ENV NEXT_PUBLIC_LATENTLAB_APP=$NEXT_PUBLIC_LATENTLAB_APP
# Docker images are always the web surface (the DMG bakes electron).
ENV NEXT_PUBLIC_LATENTLAB_SURFACE=$NEXT_PUBLIC_LATENTLAB_SURFACE
# Filescape's DMG link when the client runs without an app server to
# publish it via GET /v1/app (ADR-074). Unset elsewhere; the API value
# wins whenever one is served.
ENV NEXT_PUBLIC_FILESCAPE_DMG_URL=$NEXT_PUBLIC_FILESCAPE_DMG_URL
# Where the filescape landing's "Latent Lab" credits link. Unset = the
# credits are plain text.
ENV NEXT_PUBLIC_LATENTLAB_ENGINE_URL=$NEXT_PUBLIC_LATENTLAB_ENGINE_URL

# Copy dependencies from deps stage
COPY --from=deps /app/node_modules ./node_modules
COPY . .

# Set environment to production during build
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

# Fix TypeScript error in deck.gl dependency
RUN sed -i 's|@ts-expect-error (2564) - not assigned in the constructor|@ts-ignore - bypass TS error during build|' /app/node_modules/@deck.gl/core/src/controllers/controller.ts

# Build the application
RUN pnpm run build

# Stage 3: Production image (uses Next.js standalone output)
FROM node:20.16.0-alpine AS runner
WORKDIR /app

# Define build arguments again for the final stage
ARG NEXT_PUBLIC_API_URL
ARG NEXT_PUBLIC_WEBSOCKET_URL
ARG NEXT_PUBLIC_MAX_UPLOAD_ROWS
ARG NEXT_PUBLIC_MIN_UPLOAD_ROWS
ARG NEXT_PUBLIC_MAX_UPLOAD_FILES
ARG NEXT_PUBLIC_MIN_UPLOAD_FILES
ARG NEXT_PUBLIC_OCR_PARSING
ARG NEXT_PUBLIC_LATENTLAB_APP=platform
ARG NEXT_PUBLIC_LATENTLAB_SURFACE=web
ARG NEXT_PUBLIC_FILESCAPE_DMG_URL
ARG NEXT_PUBLIC_LATENTLAB_ENGINE_URL

# Set runtime environment variables from ARGs
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_WEBSOCKET_URL=$NEXT_PUBLIC_WEBSOCKET_URL
ENV NEXT_PUBLIC_MAX_UPLOAD_ROWS=$NEXT_PUBLIC_MAX_UPLOAD_ROWS
ENV NEXT_PUBLIC_MIN_UPLOAD_ROWS=$NEXT_PUBLIC_MIN_UPLOAD_ROWS
ENV NEXT_PUBLIC_MAX_UPLOAD_FILES=$NEXT_PUBLIC_MAX_UPLOAD_FILES
ENV NEXT_PUBLIC_MIN_UPLOAD_FILES=$NEXT_PUBLIC_MIN_UPLOAD_FILES
ENV NEXT_PUBLIC_OCR_PARSING=$NEXT_PUBLIC_OCR_PARSING
# Branded app this image is (ADR-074): platform | mirror | filescape.
ENV NEXT_PUBLIC_LATENTLAB_APP=$NEXT_PUBLIC_LATENTLAB_APP
# Docker images are always the web surface (the DMG bakes electron).
ENV NEXT_PUBLIC_LATENTLAB_SURFACE=$NEXT_PUBLIC_LATENTLAB_SURFACE
# Filescape's DMG link when the client runs without an app server to
# publish it via GET /v1/app (ADR-074). Unset elsewhere; the API value
# wins whenever one is served.
ENV NEXT_PUBLIC_FILESCAPE_DMG_URL=$NEXT_PUBLIC_FILESCAPE_DMG_URL
# Where the filescape landing's "Latent Lab" credits link. Unset = the
# credits are plain text.
ENV NEXT_PUBLIC_LATENTLAB_ENGINE_URL=$NEXT_PUBLIC_LATENTLAB_ENGINE_URL
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

# Add a non-root user for security
RUN addgroup --system --gid 1001 nodejs
RUN adduser --system --uid 1001 nextjs

# Copy public assets
COPY --from=builder --chown=nextjs:nodejs /app/public ./public

# Copy standalone server (includes only required node_modules)
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
# Copy static assets (not included in standalone output)
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

# Next.js standalone output omits the runtime cache dir; the prerender +
# image-optimizer caches mkdir it on first write and crash if they can't
# (ENOENT, then a downstream `null.digest` that cuts the RSC stream).
RUN mkdir -p .next/cache && chown -R nextjs:nodejs .next/cache

# Switch to non-root user for security
USER nextjs

# Expose port 3000
EXPOSE 3000
ENV PORT=3000
ENV HOSTNAME="0.0.0.0"

# Start the standalone server directly with Node
CMD ["node", "server.js"]