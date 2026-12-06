#!/bin/sh
# Export the draw.io sources in paper/figures/diagrams/ to cropped PDFs.
# Needs draw.io Desktop (brew install --cask drawio). Run it after editing a .drawio file.
set -eu
cd "$(dirname "$0")/../paper/figures/diagrams"
for f in *.drawio; do
  drawio --export --format pdf --crop --output "${f%.drawio}.pdf" "$f" 2>/dev/null
done
