#!/usr/bin/env python3
"""CPUNKS multi-wallet hunter.

Runs one worker per wallet. Each wallet respects delay independently.
Use proxy file for real parallelism because the API also rate-limits by IP.
"""

from __future__ import annotations

import json
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from eth_account import Account
from web3 import Web3

from cpunks_bot import (
    API_URL,
    estimate_and_send_mint,
    find_mint_code,
    get_active_batch,
    sign_mint_code,
)

load_dotenv(".env.multi")

STATE_FILE = Path("cpunks_multi_state.json")
RESULTS_FILE = Path("cpunks_multi_results.jsonl")
STOP_FILE = Path("STOP")

lock = threading.Lock()
stop_event = threading.Event()


def now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def log(worker: str, msg: str) -> None:
    with lock:
        print(f"[{now()}] [{worker}] {msg}", flush=True)


def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            return {}
    return {}


def save_state(state: dict[str, Any]) -> None:
    with lock:
        STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True))


def append_result(item: dict[str, Any]) -> None:
    with lock:
        with RESULTS_FILE.open("a") as f:
            f.write(json.dumps(item, sort_keys=True) + "\n")


def load_wallets() -> list[dict[str, str]]:
    wallets = []
    for key, val in sorted(os.environ.items()):
        if key.startswith("PRIVATE_KEY_") and val.strip():
            pk = val.strip()
            acct = Account.from_key(pk)
            wallets.append({"name": key.replace("PRIVATE_KEY_", "W"), "private_key": pk, "address": acct.address})
    return wallets


def load_proxies() -> list[str]:
    proxy_file = os.getenv("PROXY_FILE")
    if not proxy_file:
        proxy = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
        return [proxy] if proxy else []
    p = Path(proxy_file)
    if not p.exists():
        return []
    return [line.strip() for line in p.read_text().splitlines() if line.strip() and not line.startswith("#")]


def make_session(proxy: str | None) -> requests.Session:
    s = requests.Session()
    if proxy:
        s.proxies.update({"http": proxy, "https": proxy})
    return s


def pick_timestamp(start: int, end: int, tried: set[int]) -> int | None:
    for _ in range(1000):
        ts = random.randint(start, end)
        if ts not in tried:
            return ts
    for ts in range(start, end + 1):
        if ts not in tried:
            return ts
    return None


def wallet_already_minted(address: str) -> bool:
    if not RESULTS_FILE.exists():
        return False
    for line in RESULTS_FILE.read_text().splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except Exception:
            continue
        if item.get("wallet", "").lower() == address.lower() and item.get("status") == "tx_sent":
            return True
    return False


def worker(wallet: dict[str, str], proxy: str | None) -> None:
    name = wallet["name"]
    address = Web3.to_checksum_address(wallet["address"])
    pk = wallet["private_key"]
    delay = float(os.getenv("DELAY_PER_WALLET", "11.2"))
    rpc = os.getenv("RPC_URL", "https://eth.drpc.org")
    auto_mint = os.getenv("AUTO_MINT", "true").lower() in {"1", "true", "yes", "y"}
    gas_multiplier = float(os.getenv("GAS_MULTIPLIER", "1.25"))
    session = make_session(proxy)
    state = load_state()

    if wallet_already_minted(address):
        log(name, f"skip {address}: already minted once")
        return

    log(name, f"start {address} proxy={'ON' if proxy else 'OFF'} auto_mint={auto_mint}")

    while not stop_event.is_set():
        if STOP_FILE.exists():
            log(name, "STOP file found, exiting")
            return

        try:
            batch = get_active_batch(session)
            if not batch:
                log(name, "no active batch, sleep 5s")
                time.sleep(5)
                continue

            wallet_state = state.setdefault(address, {})
            tried_key = f"batch_{batch.batch}_tried"
            tried = set(map(int, wallet_state.setdefault(tried_key, [])))
            ts = pick_timestamp(batch.start, batch.end, tried)
            if ts is None:
                log(name, f"batch {batch.batch}: all local timestamps tried")
                time.sleep(10)
                continue

            res = find_mint_code(session, ts, address)
            err = res.get("error")

            if res.get("ok") and res.get("mintCode"):
                mint_code = res["mintCode"]
                log(name, f"🎯 HIT batch={batch.batch} ts={ts} code={mint_code}")

                sig = None
                for attempt in range(1, 8):
                    sig_res = sign_mint_code(session, mint_code, address)
                    if sig_res.get("ok") and sig_res.get("signature"):
                        sig = sig_res
                        break
                    wait_s = int(sig_res.get("retryInMs", 5000)) / 1000 + 1 if sig_res.get("error") in {"rate_limit", "rate_limit_wallet"} else 3
                    log(name, f"signature retry {attempt}: {sig_res.get('error')} wait {wait_s:.1f}s")
                    time.sleep(wait_s)

                if not sig:
                    append_result({"wallet": address, "timestamp": ts, "mintCode": mint_code, "status": "signature_failed"})
                    log(name, "signature failed, keep hunting")
                    continue

                result = {
                    "wallet": address,
                    "timestamp": ts,
                    "mintCode": mint_code,
                    "signature": sig["signature"],
                    "priceWei": str(sig.get("priceWei", "1111000000000000")),
                    "batch": batch.batch,
                }

                if auto_mint:
                    try:
                        tx = estimate_and_send_mint(
                            rpc,
                            pk,
                            mint_code,
                            sig["signature"],
                            int(sig.get("priceWei", "1111000000000000")),
                            gas_multiplier,
                        )
                        result["tx"] = tx
                        result["status"] = "tx_sent"
                        log(name, f"✅ TX https://etherscan.io/tx/{tx}")
                    except Exception as exc:
                        result["status"] = "mint_failed"
                        result["error"] = str(exc)
                        log(name, f"❌ mint failed: {exc}")
                else:
                    result["status"] = "hit_only"

                append_result(result)
                if result.get("status") == "tx_sent":
                    log(name, "mint success; stop this wallet so it will not mint again")
                    return
                # If hit-only or mint failed, keep going unless stopped.
                time.sleep(delay)
                continue

            if err in {"invalid_timestamp", "timestamp_already_used", "timestamp_already_issued"}:
                tried.add(ts)
                wallet_state[tried_key] = sorted(tried)
                save_state(state)
                if len(tried) % 5 == 0 or err != "invalid_timestamp":
                    log(name, f"batch={batch.batch} tries={len(tried)} ts={ts} {err}")
                time.sleep(delay)
                continue

            if err in {"rate_limit", "rate_limit_wallet"}:
                wait_s = int(res.get("retryInMs", 10000)) / 1000 + 1
                log(name, f"rate_limit wait {wait_s:.1f}s")
                time.sleep(wait_s)
                continue

            log(name, f"unexpected {res}, sleep 10s")
            time.sleep(10)
        except Exception as exc:
            log(name, f"error: {exc}; sleep 10s")
            time.sleep(10)


def main() -> int:
    wallets = load_wallets()
    if not wallets:
        print("No PRIVATE_KEY_XX found in .env.multi")
        return 1

    proxies = load_proxies()
    max_workers = int(os.getenv("MAX_WORKERS", str(len(wallets))))

    print(f"Loaded wallets: {len(wallets)}")
    print(f"Loaded proxies: {len(proxies)}")
    print(f"Max workers: {max_workers}")
    print("Create file named STOP in this folder to stop gracefully.")

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        for i, w in enumerate(wallets):
            proxy = proxies[i % len(proxies)] if proxies else None
            ex.submit(worker, w, proxy)
        try:
            while True:
                time.sleep(2)
        except KeyboardInterrupt:
            stop_event.set()
            print("Stopping...")
            return 130


if __name__ == "__main__":
    raise SystemExit(main())
