#!/usr/bin/env bash
# Builds the deployment package for all Lambda functions into build/package/.
# Terraform zips this directory (archive_file), so run this before `terraform apply`.
set -euo pipefail
cd "$(dirname "$0")"

PKG=build/package
rm -rf build && mkdir -p "$PKG"

# Pure-Python dependencies, resolved for the Lambda runtime (Python 3.12, arm64).
python3 -m pip install --quiet --target "$PKG" --only-binary=:all: \
  --python-version 3.12 --implementation cp --platform manylinux2014_aarch64 \
  -r requirements.txt

cp ./*.py "$PKG/"

# Amazon RDS CA bundle, so the functions verify the database TLS certificate.
curl -fsSL https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem -o "$PKG/rds-global-bundle.pem"

find "$PKG" -name '__pycache__' -type d -prune -exec rm -rf {} +
echo "package ready: $(du -sh "$PKG" | cut -f1) in $PKG"
