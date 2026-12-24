#!/bin/bash
set -e
cd "$(dirname "$0")"
for py in .venv/bin/python ../.venv/bin/python python3; do
  if command -v "$py" >/dev/null; then exec "$py" solar_tracker_gui.py --demo; fi
done
echo "Python 3 is required"
exit 1
