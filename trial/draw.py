#!/usr/bin/env python3
"""Reproduces the flexibility-trial draw (see RULES.md):  python3 draw.py <H>"""
import hashlib, os, sys
H = sys.argv[1].strip().lower()
assert len(H) == 40 and all(c in "0123456789abcdef" for c in H), "H must be a 40-hex git hash"
pool = [l.strip() for l in open(os.path.join(os.path.dirname(__file__), "POOL.txt")) if l.strip()]
remaining, drawn = list(pool), []
for k in range(4):
    d = int(hashlib.sha256(f"{H}:{k}".encode()).hexdigest(), 16) % len(remaining)
    drawn.append(remaining.pop(d))
for n, p in enumerate(drawn, 1):
    print(f"{n}. {p}")
