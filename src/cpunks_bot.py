#!/usr/bin/env python3
"""
CPUNKS hunter + optional auto-minter.

Install:
  python3 -m venv .venv && source .venv/bin/activate
  pip install -r requirements.txt

Hunt only:
  python3 cpunks_bot.py --wallet 0xYOUR_WALLET

Hunt + auto mint:
  PRIVATE_KEY=0xYOUR_PRIVATE_KEY python3 cpunks_bot.py --auto-mint

Optional proxy:
  HTTPS_PROXY=http://user:pass@host:port python3 cpunks_bot.py --wallet 0x...
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
from eth_account import Account
from hexbytes import HexBytes
from web3 import Web3

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

BASE_URL = "https://unixpunks.xyz"
API_URL = f"{BASE_URL}/api"
CONTRACT_ADDRESS = Web3.to_checksum_address("0x9E464d954E07abeD84081F399feE729FF99f8f93")
DEFAULT_RPC = "https://eth.drpc.org"
MINT_ABI = [
    {
        "type": "function",
        "name": "mint",
        "stateMutability": "payable",
        "inputs": [
            {"name": "mintCode", "type": "bytes32"},
            {"name": "signature", "type": "bytes"},
        ],
        "outputs": [],
    }
]
STATE_FILE = Path("cpunks_state.json")
RESULT_FILE = Path("cpunks_hit.json")


@dataclass
class ActiveBatch:
    batch: int
    start: int
    end: int
    consumed: int
    total_winners: int


def now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def log(msg: str) -> None:
    print(f"[{now()}] {msg}", flush=True)


def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            return {}
    return {}


def save_state(state: dict[str, Any]) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True))


def request_json(session: requests.Session, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    headers = kwargs.pop("headers", {})
    headers.setdefault("content-type", "application/json")
    headers.setdefault("user-agent", "Mozilla/5.0 CPUNKS-Hunter/1.0")
    resp = session.request(method, url, headers=headers, timeout=25, **kwargs)
    try:
        data = resp.json()
    except Exception:
        data = {"ok": False, "error": f"non_json_http_{resp.status_code}", "text": resp.text[:300]}
    if resp.status_code >= 400 and "error" not in data:
        data["error"] = f"http_{resp.status_code}"
    return data


def get_active_batch(session: requests.Session) -> ActiveBatch | None:
    data = request_json(session, "GET", f"{API_URL}/schedule")
    active = data.get("activeBatch")
    if not active:
        return None
    for w in data.get("windows", []):
        if w.get("batch") == active and not w.get("soldOut"):
            return ActiveBatch(
                batch=int(w["batch"]),
                start=int(w["tsRangeStart"]),
                end=int(w["tsRangeEnd"]),
                consumed=int(w.get("consumedCount", 0)),
                total_winners=int(w.get("timestampsCount", 1111)),
            )
    return None


def find_mint_code(session: requests.Session, timestamp: int, wallet: str) -> dict[str, Any]:
    payload = {"timestamp": int(timestamp), "wallet": wallet}
    return request_json(session, "POST", f"{API_URL}/find-mint-code", data=json.dumps(payload))


def sign_mint_code(session: requests.Session, mint_code: str, wallet: str) -> dict[str, Any]:
    payload = {"mintCode": mint_code, "wallet": wallet}
    return request_json(session, "POST", f"{API_URL}/sign-mint-code", data=json.dumps(payload))


def derive_wallet(private_key: str) -> str:
    return Account.from_key(private_key).address


def estimate_and_send_mint(
    rpc_url: str,
    private_key: str,
    mint_code: str,
    signature: str,
    price_wei: int,
    gas_multiplier: float,
) -> str:
    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 30}))
    if not w3.is_connected():
        raise RuntimeError(f"RPC not connected: {rpc_url}")

    acct = Account.from_key(private_key)
    wallet = Web3.to_checksum_address(acct.address)
    contract = w3.eth.contract(address=CONTRACT_ADDRESS, abi=MINT_ABI)

    mint_code_bytes = HexBytes(mint_code)
    sig_bytes = HexBytes(signature)
    nonce = w3.eth.get_transaction_count(wallet)
    chain_id = w3.eth.chain_id
    balance = w3.eth.get_balance(wallet)

    tx_base = {
        "from": wallet,
        "value": int(price_wei),
        "nonce": nonce,
        "chainId": chain_id,
    }

    gas_est = contract.functions.mint(mint_code_bytes, sig_bytes).estimate_gas(tx_base)
    gas_limit = int(gas_est * gas_multiplier)

    latest = w3.eth.get_block("latest")
    base_fee = latest.get("baseFeePerGas")
    if base_fee is not None:
        priority = w3.to_wei(0.05, "gwei")
        max_fee = int(base_fee * 2 + priority)
        tx_base.update({
            "type": 2,
            "maxPriorityFeePerGas": priority,
            "maxFeePerGas": max_fee,
            "gas": gas_limit,
        })
        max_cost = price_wei + gas_limit * max_fee
        log(f"Gas estimate {gas_est}, limit {gas_limit}, maxFee {max_fee / 1e9:.4f} gwei")
    else:
        gas_price = w3.eth.gas_price
        tx_base.update({"gasPrice": gas_price, "gas": gas_limit})
        max_cost = price_wei + gas_limit * gas_price
        log(f"Gas estimate {gas_est}, limit {gas_limit}, gasPrice {gas_price / 1e9:.4f} gwei")

    log(f"Balance {balance / 1e18:.6f} ETH | max needed {max_cost / 1e18:.6f} ETH")
    if balance < max_cost:
        raise RuntimeError("Balance tidak cukup untuk worst-case gas. Top up atau tunggu gas turun.")

    tx = contract.functions.mint(mint_code_bytes, sig_bytes).build_transaction(tx_base)
    signed = acct.sign_transaction(tx)
    raw_tx = getattr(signed, "rawTransaction", None) or getattr(signed, "raw_transaction")
    tx_hash = w3.eth.send_raw_transaction(raw_tx)
    return tx_hash.hex()


def pick_timestamp(batch: ActiveBatch, tried: set[int], sequential: bool) -> int | None:
    if sequential:
        for ts in range(batch.start, batch.end + 1):
            if ts not in tried:
                return ts
        return None
    for _ in range(1000):
        ts = random.randint(batch.start, batch.end)
        if ts not in tried:
            return ts
    remaining = [ts for ts in range(batch.start, batch.end + 1) if ts not in tried]
    return random.choice(remaining) if remaining else None


def main() -> int:
    parser = argparse.ArgumentParser(description="CPUNKS hunter + optional auto-minter")
    parser.add_argument("--wallet", help="Ethereum wallet address for hunt-only mode")
    parser.add_argument("--private-key", default=os.getenv("PRIVATE_KEY"), help="Private key, or set PRIVATE_KEY env")
    parser.add_argument("--rpc", default=os.getenv("RPC_URL", DEFAULT_RPC), help="Ethereum RPC URL")
    parser.add_argument("--auto-mint", action="store_true", help="Auto mint immediately after HIT")
    parser.add_argument("--delay", type=float, default=11.2, help="Delay between requests, default 11.2s")
    parser.add_argument("--sequential", action="store_true", help="Try timestamps sequentially instead of random")
    parser.add_argument("--gas-multiplier", type=float, default=1.25, help="Gas limit multiplier")
    args = parser.parse_args()

    if args.private_key:
        wallet = derive_wallet(args.private_key)
    elif args.wallet:
        wallet = Web3.to_checksum_address(args.wallet)
    else:
        parser.error("Need --wallet or PRIVATE_KEY/--private-key")

    if args.auto_mint and not args.private_key:
        parser.error("--auto-mint needs PRIVATE_KEY/--private-key")

    session = requests.Session()
    state = load_state()
    tried_by_batch: dict[str, list[int]] = state.setdefault("tried_by_batch", {})

    log(f"Wallet: {wallet}")
    log(f"Auto mint: {'ON' if args.auto_mint else 'OFF'}")
    log(f"Proxy HTTPS_PROXY: {'ON' if os.getenv('HTTPS_PROXY') or os.getenv('HTTP_PROXY') else 'OFF'}")

    attempts = 0
    while True:
        batch = get_active_batch(session)
        if not batch:
            log("Tidak ada active batch. Sleep 10s...")
            time.sleep(10)
            continue

        key = str(batch.batch)
        tried = set(map(int, tried_by_batch.setdefault(key, [])))
        remaining_winners = max(batch.total_winners - batch.consumed, 0)
        remaining_seconds = (batch.end - batch.start + 1) - len(tried)
        chance = (remaining_winners / remaining_seconds * 100) if remaining_seconds else 0
        log(
            f"Batch {batch.batch} live | range {batch.start}-{batch.end} | "
            f"claimed {batch.consumed}/{batch.total_winners} | tried {len(tried)} | chance ~{chance:.2f}%"
        )

        ts = pick_timestamp(batch, tried, args.sequential)
        if ts is None:
            log("Semua timestamp batch ini sudah dicoba lokal. Sleep 15s...")
            time.sleep(15)
            continue

        res = find_mint_code(session, ts, wallet)
        err = res.get("error")

        if res.get("ok") and res.get("mintCode"):
            mint_code = res["mintCode"]
            RESULT_FILE.write_text(json.dumps({"wallet": wallet, "timestamp": ts, "mintCode": mint_code}, indent=2))
            log(f"🎯 HIT! timestamp={ts}")
            log(f"MintCode: {mint_code}")

            sig = sign_mint_code(session, mint_code, wallet)
            if not sig.get("ok"):
                log(f"Signature gagal: {sig}")
                return 2
            signature = sig["signature"]
            price_wei = int(sig.get("priceWei", "1111000000000000"))
            RESULT_FILE.write_text(json.dumps({
                "wallet": wallet,
                "timestamp": ts,
                "mintCode": mint_code,
                "signature": signature,
                "priceWei": str(price_wei),
            }, indent=2))
            log(f"Signature OK | price {price_wei / 1e18:.6f} ETH")

            if not args.auto_mint:
                log("AUTO_MINT OFF. Paste mintCode di web atau run ulang dengan --auto-mint.")
                return 0

            try:
                tx_hash = estimate_and_send_mint(
                    args.rpc,
                    args.private_key,
                    mint_code,
                    signature,
                    price_wei,
                    args.gas_multiplier,
                )
                log(f"✅ TX sent: https://etherscan.io/tx/{tx_hash}")
                return 0
            except Exception as exc:
                log(f"❌ Mint tx gagal: {exc}")
                return 3

        # Mark only non-rate-limited attempts as tried.
        if err in {"invalid_timestamp", "timestamp_already_used", "timestamp_already_issued"}:
            tried.add(ts)
            tried_by_batch[key] = sorted(tried)
            save_state(state)
            attempts += 1
            if attempts % 5 == 0 or err != "invalid_timestamp":
                log(f"{attempts} tries | ts={ts} | {err}")
            time.sleep(args.delay)
            continue

        if err in {"rate_limit", "rate_limit_wallet"}:
            retry_ms = int(res.get("retryInMs", 10000))
            wait_s = retry_ms / 1000 + 1.0
            log(f"Rate limit ({err}), wait {wait_s:.1f}s")
            time.sleep(wait_s)
            continue

        log(f"Unexpected response ts={ts}: {res}. Sleep 10s...")
        time.sleep(10)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        log("Stopped by user")
        raise SystemExit(130)
