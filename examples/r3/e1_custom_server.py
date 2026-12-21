#!/usr/bin/env python3
"""Test-only Loomind server launcher with a synthetic provider for E1 injection checks."""
from __future__ import annotations
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
import uvicorn
from loomind_bench.config import load_config
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.providers import default_provider_registry
from loomind_bench.web.server import create_app
from tests.test_r3_e1_acceptance import InjectedProvider

def main():
    site = sys.argv[1]; port = int(sys.argv[2])
    cfg = load_config(site)
    db = LoomindDB(cfg.db_path, cfg)
    registry = default_provider_registry([InjectedProvider()])
    app = create_app(cfg, db, provider_registry=registry)
    uvicorn.run(app, host='127.0.0.1', port=port, log_level='info')

if __name__ == '__main__':
    main()
