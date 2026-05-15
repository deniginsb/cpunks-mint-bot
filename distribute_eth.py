#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import time
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv
from eth_account import Account
from web3 import Web3

load_dotenv('.env')

RPC_URL = os.getenv('RPC_URL', 'https://eth.drpc.org')
PRIVATE_KEY = os.getenv('PRIVATE_KEY')
SRC_EXPECTED = '0xEaC2AaEd4345B011B1c7B9d53a2Be4A8D3BDA66d'
ADDR_FILE = Path('wallets_to_fund.txt')
OUT_FILE = Path('distribute_results.jsonl')

if not PRIVATE_KEY:
    raise SystemExit('PRIVATE_KEY missing in .env')

w3 = Web3(Web3.HTTPProvider(RPC_URL, request_kwargs={'timeout': 30}))
if not w3.is_connected():
    raise SystemExit(f'RPC not connected: {RPC_URL}')

acct = Account.from_key(PRIVATE_KEY)
src = Web3.to_checksum_address(acct.address)
if src.lower() != SRC_EXPECTED.lower():
    raise SystemExit(f'Wrong source wallet: {src}')

recipients = [Web3.to_checksum_address(x.strip()) for x in ADDR_FILE.read_text().splitlines() if x.strip()]
if len(recipients) != 10:
    raise SystemExit(f'Expected 10 recipients, got {len(recipients)}')

balance = w3.eth.get_balance(src)
latest = w3.eth.get_block('latest')
base_fee = latest.get('baseFeePerGas') or w3.eth.gas_price
priority = w3.to_wei(0.05, 'gwei')
max_fee = int(base_fee * 2 + priority)
# 10 transfers + buffer for possible replacement/spike
reserve = int(21000 * max_fee * len(recipients) * Decimal('1.40'))
amount_each = (balance - reserve) // len(recipients)
min_each = w3.to_wei(Decimal('0.00118'), 'ether')

print(f'source: {src}')
print(f'balance: {balance / 1e18:.9f} ETH')
print(f'baseFee: {base_fee / 1e9:.4f} gwei | maxFee: {max_fee / 1e9:.4f} gwei')
print(f'reserve: {reserve / 1e18:.9f} ETH')
print(f'amount_each: {amount_each / 1e18:.9f} ETH')
print(f'total_send: {amount_each * len(recipients) / 1e18:.9f} ETH')

if amount_each <= 0:
    raise SystemExit('amount_each <= 0')
if amount_each < min_each:
    print(f'WARNING: amount_each below recommended min 0.00118 ETH, current {amount_each / 1e18:.9f}')

chain_id = w3.eth.chain_id
sent = []

for i, to in enumerate(recipients, 1):
    nonce = w3.eth.get_transaction_count(src, 'pending')
    tx = {
        'chainId': chain_id,
        'from': src,
        'to': to,
        'value': int(amount_each),
        'nonce': nonce,
        'gas': 21000,
        'type': 2,
        'maxPriorityFeePerGas': priority,
        'maxFeePerGas': max_fee,
    }
    signed = acct.sign_transaction(tx)
    raw_tx = getattr(signed, 'rawTransaction', None) or getattr(signed, 'raw_transaction')
    tx_hash = w3.eth.send_raw_transaction(raw_tx).hex()
    item = {'i': i, 'to': to, 'amountWei': str(amount_each), 'amountEth': f'{amount_each / 1e18:.9f}', 'tx': tx_hash}
    sent.append(item)
    with OUT_FILE.open('a') as f:
        f.write(json.dumps(item, sort_keys=True) + '\n')
    print(f'{i:02d}. sent {amount_each / 1e18:.9f} ETH -> {to} | {tx_hash}')
    time.sleep(2.5)

print('waiting receipts...')
for item in sent:
    receipt = w3.eth.wait_for_transaction_receipt(item['tx'], timeout=180)
    print(f"receipt {item['i']:02d}: status={receipt.status} block={receipt.blockNumber} gasUsed={receipt.gasUsed}")

remaining = w3.eth.get_balance(src)
print(f'remaining: {remaining / 1e18:.9f} ETH')
