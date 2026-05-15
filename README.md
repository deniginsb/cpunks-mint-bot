# CPUNKS Mint Bot

Bot buat hunt timestamp CPUNKS dan optional auto-mint Ethereum mainnet.

## Setup

```bash
cd /root/cpunks-mint-bot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
cp .env.multi.example .env.multi
```

## Single wallet

```bash
python3 src/cpunks_bot.py --auto-mint --delay 11.2
```

Config single wallet ada di `.env`.

## Multi wallet 10x

Wallet sudah dibuat di:

- `.env.multi` private keys (Sensitive, ignored by git)
- `wallets/*.json` backup per wallet (Sensitive, ignored by git)
- `wallets_to_fund.txt` daftar address untuk funding (Sensitive, ignored by git)

Run:

```bash
python3 src/cpunks_multi_bot.py
```

Stop graceful:

```bash
touch STOP
```

Hapus STOP sebelum run lagi:

```bash
rm -f STOP
```

Hasil TX disimpan di:

```bash
cpunks_multi_results.jsonl
```

## Proxy

Kalau punya residential proxy list, isi `proxies.txt`:

```txt
http://user:pass@host1:port
http://user:pass@host2:port
```

Lalu edit `.env.multi`:

```env
PROXY_FILE=proxies.txt
```

Catatan:
- Tanpa proxy, 10 wallet tetap bisa jalan tapi IP rate-limit bisa bikin lambat.
- Dengan 10 residential proxy beda IP, chance speed jauh lebih bagus.
- Jangan pakai proxy gratis/random karena script pegang private key dan auto-mint.

## Funding

Saran per wallet minimal 0.0015 ETH.
Kalau gas agak naik, lebih aman 0.002 ETH per wallet.
