#!/bin/bash
# Local deployment script
set -e

echo "🚀 Deploying Vaeloom locally..."

# Check environment
if [ ! -f .env ]; then
  cp .env.example .env
  echo "📝 Created .env from template"
fi

# Start infrastructure
docker compose up -d postgres redis
echo "⏳ Waiting for infrastructure..."
sleep 5

# Run migrations
uv run --project apps/api alembic upgrade head

# Seed local demo database (SQLite demo.db / dev seed)
uv run --project apps/api python apps/api/scripts/seed.py --reset

# Build and start services (bare `pnpm dev` is disabled fail-fast — use targets)
pnpm build
pnpm dev:web &
pnpm dev:be &

echo "✅ Local deployment complete"
echo "   Web: http://localhost:3000"
echo "   API: http://localhost:8000"
echo "   AI:  http://localhost:8000"
