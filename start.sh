#!/usr/bin/env bash
set -e

echo ""
echo " ======================================"
echo "  YT Pipeline — Starting server..."
echo " ======================================"
echo ""

# Create venv if missing
if [ ! -d "venv" ]; then
  echo " Creating virtual environment..."
  python3 -m venv venv
fi

source venv/bin/activate

echo " Installing / updating dependencies..."
pip install -q -r requirements.txt

mkdir -p auth downloads logs

if [ ! -f "auth/client_secrets.json" ]; then
  echo ""
  echo " ⚠  WARNING: auth/client_secrets.json not found!"
  echo "    See SETUP.md for OAuth setup instructions."
  echo ""
fi

echo " Open http://localhost:5000 in your browser"
echo " Press Ctrl+C to stop"
echo ""

OAUTHLIB_INSECURE_TRANSPORT=1 python server.py
