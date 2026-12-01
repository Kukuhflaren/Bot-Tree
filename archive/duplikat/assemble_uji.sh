#!/bin/sh
set -e
cd "$(dirname "$0")"
cat uji_demo_unified.py.part1 uji_demo_unified.py.part2 > uji_demo_unified.py
echo "Assembled uji_demo_unified.py ($(wc -c < uji_demo_unified.py) bytes)"
python3 -c "import ast; ast.parse(open('uji_demo_unified.py',encoding='utf-8').read()); print('syntax OK')"
