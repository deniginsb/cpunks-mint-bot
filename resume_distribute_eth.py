#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from dotenv import load_dotenv
from eth_account import Account
from web3 import Web3

load_dotenv('.env')
RPC_URL = os.getenv('RPC_URL', 'https://eth.drpc.org')
PRIVATE_KEY = os.getenv('PRIVATE_KEY')
SRC_EXPECTED = '0xEaC2AaEd4345B011B1c7B9d53a2Be4A8D3BDA66d'
TARGET_WEI = Web3.to_wei('0.001269906', 'ether')
ADDR_FILE = Path('wallets_to_fund.txt')
OUT_FILE = Path('distribute_results.jsonl')

w3 = Web3(Web3.HTTPProvider(RPC_URL, request_kwargs={'timeout': 30}))
acct = Account.from_key(PRIVATE_KEY)
src = Web3.to_checksum_address(acct.address)
assert src.lower() == SRC_EXPECTED.lower(), src
recipients = [Web3.to_checksum_address(x.strip()) for x in ADDR_FILE.read_text().splitlines() if x.strip()]
chain_id = w3.eth.chain_id
latest = w3.eth.get_block('latest')
base_fee = latest.get('baseFeePerGas') or w3.eth.gas_price
priority = w3.to_wei(0.05, 'gwei')
max_fee = int(base_fee * 2 + priority)

print('source', src)
print('source balance', w3.eth.get_balance(src) / 1e18)
print('target each', TARGET_WEI / 1e18)
print('maxFee gwei', max_fee / 1e9)

# wait previous sent tx receipts if any
if OUT_FILE.exists():
    for line in OUT_FILE.read_text().splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        try:
            rec = w3.eth.get_transaction_receipt(item['tx'])
            print('prev', item['i'], item['tx'], 'status', rec.status)
        except Exception:
            print('prev pending', item['i'], item['tx'])

for i, to in enumerate(recipients, 1):
    bal = w3.eth.get_balance(to)
    if bal >= TARGET_WEI - Web3.to_wei('0.00000001', 'ether'):
        print(f'{i:02d}. skip funded {to} bal={bal/1e18:.9f}')
        continue

    src_bal = w3.eth.get_balance(src)
    max_cost = TARGET_WEI + 21000 * max_fee
    if src_bal < max_cost:
        print(f'STOP insufficient source balance {src_bal/1e18:.9f}, need {max_cost/1e18:.9f}')
        break

    for attempt in range(1, 5):
        try:
            nonce = w3.eth.get_transaction_count(src, 'pending')
            tx = {
                'chainId': chain_id,
                'from': src,
                'to': to,
                'value': int(TARGET_WEI),
                'nonce': nonce,
                'gas': 21000,
                'type': 2,
                'maxPriorityFeePerGas': priority,
                'maxFeePerGas': max_fee,
            }
            signed = acct.sign_transaction(tx)
            raw_tx = getattr(signed, 'rawTransaction', None) or getattr(signed, 'raw_transaction')
            tx_hash = w3.eth.send_raw_transaction(raw_tx).hex()
            item = {'i': i, 'to': to, 'amountWei': str(TARGET_WEI), 'amountEth': f'{TARGET_WEI/1e18:.9f}', 'tx': tx_hash}
            with OUT_FILE.open('a') as f:
                f.write(json.dumps(item, sort_keys=True) + '\n')
            print(f'{i:02d}. sent -> {to} | {tx_hash}')
            rec = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=180)
            print(f'    receipt status={rec.status} block={rec.blockNumber}')
            time.sleep(1)
            break
        except Exception as exc:
            print(f'{i:02d}. attempt {attempt} error: {exc}')
            time.sleep(5)

print('final source balance', w3.eth.get_balance(src) / 1e18)
print('recipient balances:')
for i, to in enumerate(recipients, 1):
    print(f'{i:02d}. {to} {w3.eth.get_balance(to)/1e18:.9f}')
