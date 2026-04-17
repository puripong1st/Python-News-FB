#!/usr/bin/env bash
# setup.sh — Install dependencies and Playwright browser
set -e
echo "📦 Installing Python packages..."
pip install -r requirements.txt --break-system-packages

echo "🌐 Installing Playwright Chromium..."
playwright install chromium

echo "📁 Creating data directories..."
mkdir -p data logs config

echo "✅ Setup complete! Run:  python main.py"
