#!/bin/bash
# Registry validation and lookup tests.
set -e
cd "$(dirname "$0")"
python3 -I -B test_registry.py
