#!/bin/bash
# Environment check script for Vaeloom
set -e

echo "🔍 Checking Vaeloom environment..."

check_var() {
  if [ -z "${!1}" ]; then
    echo "❌ $1 is not set"
    return 1
  else
    echo "✅ $1 is set"
  fi
}

check_command() {
  if command -v "$1" &> /dev/null; then
    echo "✅ $1 $(eval $2)"
    return 0
  else
    echo "❌ $1 is not installed"
    return 1
  fi
}

# Check commands
check_command "node" "--version"
check_command "pnpm" "--version"
check_command "docker" "--version"
check_command "git" "--version"

# Check Node version >= 22.24.0 (Dec 2026 Node 22.x security baseline)
NODE_VERSION=$(node -v | sed 's/^v//')
NODE_MAJOR=$(echo "$NODE_VERSION" | cut -d'.' -f1)
NODE_MINOR=$(echo "$NODE_VERSION" | cut -d'.' -f2)
if [ "$NODE_MAJOR" -lt 22 ] || { [ "$NODE_MAJOR" -eq 22 ] && [ "$NODE_MINOR" -lt 24 ]; }; then
  echo "❌ Node.js version must be >= 22.24.0 (found v$NODE_VERSION)"
  exit 1
fi

echo "✅ Environment ready"
