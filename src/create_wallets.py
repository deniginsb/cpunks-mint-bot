#!/usr/bin/env python3
from __future__ import annotations

import json
from pathlib import Path

from eth_account import Account

COUNT = 10
OUT_DIR = Path("wallets")
ENV_FILE = Path(".env.multi")
ADDR_FILE = Path("wallets_to_fund.txt")

OUT_DIR.mkdir(exist_ok=True)
wallets = []

for i in range(1, COUNT + 1):
    acct = Account.create()
    item = {
        "index": i,
        "address": acct.address,
        "private_key": acct.key.hex(),
    }
    wallets.append(item)
    (OUT_DIR / f"wallet_{i:02d}.json").write_text(json.dumps(item, indent=2))
    (OUT_DIR / f"wallet_{i:02d}.json").chmod(0o600)

ENV_FILE.write_text(
    "# CPUNKS multi-wallet config\n"
    "RPC_URL=https://eth.drpc.org\n"
    "AUTO_MINT=true\n"
    "DELAY_PER_WALLET=11.2\n"
    "# Optional proxy. Format examples:\n"
    "# HTTPS_PROXY=http://user:pass@host:port\n"
    "# PROXY_FILE=proxies.txt\n"
    "\n"
    + "\n".join(f"PRIVATE_KEY_{w['index']:02d}={w['private_key']}" for w in wallets)
    + "\n"
)
ENV_FILE.chmod(0o600)

ADDR_FILE.write_text("\n".join(w["address"] for w in wallets) + "\n")

print(f"Created {COUNT} wallets")
print(f"ENV: {ENV_FILE.resolve()}")
print(f"Addresses: {ADDR_FILE.resolve()}")
print("\nFund these addresses:")
for w in wallets:
    print(f"{w['index']:02d}. {w['address']}")
