#!/usr/bin/env python3
import json
import os
import time
from pathlib import Path

import requests
from dotenv import load_dotenv
from cpunks_bot import sign_mint_code, estimate_and_send_mint

load_dotenv()

hit_path = Path('cpunks_hit.json')
hit = json.loads(hit_path.read_text())
wallet = hit['wallet']
mint_code = hit['mintCode']
private_key = os.getenv('PRIVATE_KEY')
rpc = os.getenv('RPC_URL', 'https://eth.drpc.org')

if not private_key:
    raise SystemExit('PRIVATE_KEY missing in .env')

session = requests.Session()
print('wallet', wallet)
print('mintCode', mint_code)

signature = hit.get('signature')
price_wei = int(hit.get('priceWei', '1111000000000000'))

if not signature:
    for attempt in range(1, 8):
        res = sign_mint_code(session, mint_code, wallet)
        print('sign attempt', attempt, res if not res.get('signature') else {'ok': res.get('ok'), 'priceWei': res.get('priceWei'), 'signature': res.get('signature')[:18] + '...'})
        if res.get('ok') and res.get('signature'):
            signature = res['signature']
            price_wei = int(res.get('priceWei', price_wei))
            hit['signature'] = signature
            hit['priceWei'] = str(price_wei)
            hit_path.write_text(json.dumps(hit, indent=2))
            break
        if res.get('error') in ('rate_limit', 'rate_limit_wallet'):
            wait_s = int(res.get('retryInMs', 10000)) / 1000 + 1
            print('rate limited, wait', wait_s)
            time.sleep(wait_s)
        else:
            time.sleep(3)

if not signature:
    raise SystemExit('Signature still failed')

print('signature OK, sending mint tx...')
tx = estimate_and_send_mint(rpc, private_key, mint_code, signature, price_wei, 1.25)
print('TX', tx)
print('https://etherscan.io/tx/' + tx)
