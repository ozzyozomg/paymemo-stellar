# PayMemo — payment requests & memo reconciliation on Stellar

**What it does.** A small seller, freelancer, family member splitting a bill,
or an AI agent getting paid in XLM issues a payment request with a short memo
code (e.g. `PM-invoice-001-ab82`) plus a SEP-0007 `web+stellar:pay` URI a
wallet can open to pre-fill the payment. When the payer sends XLM with that
memo, PayMemo checks Horizon and confirms the *exact* payment arrived —
memo **and** amount **and** destination must all match, so copying someone's
memo with a dust payment does not fake a "paid" status. No more eyeballing a
block explorer or asking "did you pay?".

**Who it's for.** Anyone who receives XLM payments and needs to know which
invoice each payment belongs to: market sellers, freelancers, families, and
agent-payment setups where a program must verify payment before delivering.

## How to run

One command, end-to-end on **testnet** (creates two throwaway accounts,
funds them via friendbot, sends a real testnet payment carrying the request
memo, then reconciles it against Horizon):

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/python paymemo.py demo
```

Individual commands:

```bash
.venv/bin/python paymemo.py request --to G... --amount 2.5 --label invoice-001
.venv/bin/python paymemo.py check PM-invoice-001-ab82      # reconcile one request
.venv/bin/python paymemo.py history G...                   # recent txs + memos
.venv/bin/python test_paymemo.py                           # unit tests, no network
```

`check`/`history` accept `--mainnet` for read-only mainnet lookups. `demo`
is testnet-only and refuses mainnet; no real funds are ever touched.
Demo throwaway secret keys are written to `.demo_keys.json` (mode 600,
git-ignored) and never printed.

## Testnet verification

- Payee (seller) account: `GDLD2AIJJDK3NPFMTPILXCN2ALWGQ2KFF3BKPYPJWBDJRUPRKGIWZ5CI`
- Payer account: `GCTPJ7TYALBME5ZVUD5E6XR7HT2BFO4DVWGX2IVIN5CFX4DJUWT2P6OA`
- Payment request / memo: `PM-invoice-001-ab82`, 2.5 XLM
- Both accounts were created and funded on testnet via friendbot
  (verified on Horizon: payee balance 10,000 testnet XLM before payment).
- **Payment transaction hash:
  `a0db7e7647f1cc520397fa195074f72ea6e6af0b7481cffffdfca73007c2372b`**
  ([stellar.expert testnet explorer](https://stellar.expert/explorer/testnet/tx/a0db7e7647f1cc520397fa195074f72ea6e6af0b7481cffffdfca73007c2372b)).
  2.5 XLM from the payer account to the payee, carrying memo
  `PM-invoice-001-ab82`; reconciled as PAID by `paymemo.py check`.
  Note: Horizon's `POST /transactions` and `/transactions_async` submit
  endpoints timed out from the build environment (reads and friendbot
  worked fine), so the signed transaction was submitted via the Soroban
  testnet RPC `sendTransaction` endpoint instead — same transaction,
  same chain, verified on Horizon afterwards.

## How reconciliation works

1. `request` stores `{destination, amount, memo}` in `requests.json` and
   prints a SEP-0007 pay URI.
2. `check` scans recent Horizon transactions touching the destination,
   filters by exact text memo, then inspects the transaction's operations
   for a native payment to the destination of at least the requested amount
   (overpayment settles; underpayment/dust does not).
3. On a match the request is marked `paid` with the transaction hash.
4. `send_payment` is double-pay safe: if a submit times out ambiguously, it
   checks the chain for the memo payment before ever resending.

## Honest status / limitations

- Working: request creation, memo codes, SEP-0007 URIs, Horizon
  reconciliation logic, account history, unit tests (4/4 passing),
  friendbot funding of fresh testnet accounts.
- Verified end-to-end on testnet: friendbot funding, payment submit
  (via Soroban RPC, see above), and Horizon reconciliation returning
  PAID with the transaction hash.
- Deliberately out of scope for this hackathon build: web UI, non-native
  assets, multi-signature, mainnet sending, persistent database
  (`requests.json` is a local file), notifications.
- Built during Stellar Hacks: Full Orbit (DoraHacks), December 2026.

## License

MIT — see `LICENSE`.
