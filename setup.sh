#!/usr/bin/env bash
set -e

python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m playwright install

echo
read -n 1 -s -r -p "Press any key to close..."
echo
