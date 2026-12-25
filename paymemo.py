#!/usr/bin/env python3
"""
PayMemo — payment requests + memo reconciliation on Stellar (testnet by default).

Who it's for
------------
Small sellers, freelancers, families splitting bills, and AI agents that get
paid in XLM: you issue a payment request with a short memo code, the payer
sends XLM with that memo, and PayMemo checks Horizon to confirm the exact
payment arrived — no spreadsheet eyeballing, no "did you pay?" messages.

Commands
--------
  request   Create a payment request (memo code + SEP-0007 pay URI)
  check     Reconcile a request against Horizon (memo + amount + destination)
  history   List recent payments for an account, with memos
  demo      End-to-end testnet demo: fund 2 fresh accounts via friendbot,
            send a real testnet payment carrying the request memo, reconcile it

Testnet only by default. This tool never touches mainnet unless you
explicitly pass --mainnet to `check`/`history` (read-only there); `demo`
refuses mainnet outright.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import time
import urllib.parse
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

import requests
from stellar_sdk import Asset, Keypair, Network, Server, TransactionBuilder
from stellar_sdk.client.requests_client import RequestsClient
from stellar_sdk.exceptions import ConnectionError as StellarConnectionError

TESTNET_HORIZON = "https://horizon-testnet.stellar.org"
MAINNET_HORIZON = "https://horizon.stellar.org"
FRIENDBOT = "https://friendbot.stellar.org"
STORE = Path(__file__).with_name("requests.json")


# ---------------------------------------------------------------- pure logic
def make_memo(label: str) -> str:
    """Short, human-typable memo code, <= 28 bytes (Stellar text-memo limit).

    Format: PM-<label-slug>-<4 hex>. The random suffix stops two requests
    with the same label from colliding during reconciliation.
    """
    slug = "".join(c if c.isalnum() else "-" for c in label.lower()).strip("-")
    slug = (slug or "pay")[:14]
    memo = f"PM-{slug}-{secrets.token_hex(2)}"
    assert len(memo.encode()) <= 28
    return memo


def sep7_pay_uri(destination: str, amount: str, memo: str) -> str:
    """SEP-0007 `web+stellar:pay` URI a wallet can open to pre-fill payment."""
    q = urllib.parse.urlencode(
        {"destination": destination, "amount": amount,
         "memo": memo, "memo_type": "MEMO_TEXT"}
    )
    return f"web+stellar:pay?{q}"


def amount_matches(paid: str, requested: str) -> bool:
    """True if paid >= requested (overpayment still settles the request)."""
    try:
        return Decimal(paid) >= Decimal(requested)
    except InvalidOperation:
        return False


@dataclass
class PaymentRequest:
    id: str
    destination: str
    amount_xlm: str
    label: str
    memo: str
    uri: str
    created_unix: int
    status: str = "pending"          # pending | paid
    tx_hash: str | None = None


def load_store() -> list[dict]:
    if STORE.exists():
        return json.loads(STORE.read_text())
    return []


def save_store(rows: list[dict]) -> None:
    STORE.write_text(json.dumps(rows, indent=2) + "\n")


def create_request(destination: str, amount: str, label: str) -> PaymentRequest:
    Keypair.from_public_key(destination)  # raises on a malformed address
    if Decimal(amount) <= 0:
        raise ValueError("amount must be positive")
    memo = make_memo(label)
    req = PaymentRequest(
        id=memo, destination=destination, amount_xlm=str(Decimal(amount)),
        label=label, memo=memo,
        uri=sep7_pay_uri(destination, str(Decimal(amount)), memo),
        created_unix=int(time.time()),
    )
    rows = load_store()
    rows.append(asdict(req))
    save_store(rows)
    return req


# ------------------------------------------------------------------- Horizon
def horizon(mainnet: bool) -> Server:
    # Generous timeouts: Horizon submit can be slow; a short timeout here
    # would leave us unsure whether the payment landed.
    client = RequestsClient(request_timeout=30, post_timeout=90, num_retries=2)
    return Server(MAINNET_HORIZON if mainnet else TESTNET_HORIZON, client=client)


def find_payment(server: Server, destination: str, memo: str,
                 amount: str, limit: int = 50) -> dict | None:
    """Return {tx_hash, paid_amount, from} if a matching payment exists.

    Scans recent transactions touching `destination`; a match needs the
    exact memo AND a payment operation to `destination` of >= amount.
    Memo alone is not proof (anyone can copy a memo with 0.0000001 XLM).
    """
    txs = (server.transactions().for_account(destination)
           .order(desc=True).limit(limit).call())
    for tx in txs["_embedded"]["records"]:
        if tx.get("memo_type") != "text" or tx.get("memo") != memo:
            continue
        if not tx.get("successful"):
            continue
        ops = server.operations().for_transaction(tx["hash"]).call()
        for op in ops["_embedded"]["records"]:
            if (op.get("type") == "payment" and op.get("to") == destination
                    and op.get("asset_type") == "native"
                    and amount_matches(op["amount"], amount)):
                return {"tx_hash": tx["hash"], "paid_amount": op["amount"],
                        "from": op["from"]}
    return None


def check_request(req_id: str, mainnet: bool = False) -> dict:
    rows = load_store()
    row = next((r for r in rows if r["id"] == req_id), None)
    if row is None:
        raise SystemExit(f"no request with id {req_id!r} in {STORE.name}")
    hit = find_payment(horizon(mainnet), row["destination"],
                       row["memo"], row["amount_xlm"])
    if hit:
        row["status"] = "paid"
        row["tx_hash"] = hit["tx_hash"]
        save_store(rows)
    return {"request": row, "match": hit}


# ---------------------------------------------------------------------- demo
def friendbot_fund(public_key: str) -> None:
    r = requests.get(FRIENDBOT, params={"addr": public_key}, timeout=30)
    r.raise_for_status()


def send_payment(server: Server, sender: Keypair, destination: str,
                 amount: str, memo: str) -> str:
    for attempt in range(3):
        account = server.load_account(sender.public_key)
        tx = (TransactionBuilder(account, Network.TESTNET_NETWORK_PASSPHRASE,
                                 base_fee=100)
              .append_payment_op(destination, Asset.native(), amount)
              .add_text_memo(memo)
              .set_timeout(120)
              .build())
        tx.sign(sender)
        try:
            return server.submit_transaction(tx)["hash"]
        except StellarConnectionError:
            # Ambiguous: the tx may have landed despite the timeout.
            # Check before resending so we never pay twice.
            time.sleep(3)
            hit = find_payment(server, destination, memo, amount)
            if hit:
                return hit["tx_hash"]
            if attempt == 2:
                raise
            print(f"submit timed out, payment not on chain; retry {attempt + 2}/3")
    raise RuntimeError("unreachable")


def run_demo(amount: str = "2.5", label: str = "invoice-001") -> dict:
    """Real testnet end-to-end run. Fresh throwaway keys; secrets are saved
    to .demo_keys.json with mode 600 and never printed."""
    server = horizon(mainnet=False)
    payer, seller = Keypair.random(), Keypair.random()
    print(f"seller (payee): {seller.public_key}")
    print(f"payer:          {payer.public_key}")
    print("funding both accounts via friendbot ...")
    friendbot_fund(seller.public_key)
    friendbot_fund(payer.public_key)

    key_file = Path(__file__).with_name(".demo_keys.json")
    key_file.write_text(json.dumps(
        {"note": "throwaway TESTNET keys, no real value",
         "seller_secret": seller.secret, "payer_secret": payer.secret},
        indent=2))
    os.chmod(key_file, 0o600)

    req = create_request(seller.public_key, amount, label)
    print(f"\nrequest {req.id}: {amount} XLM, memo {req.memo}")
    print(f"pay URI: {req.uri}")

    print("\npayer sends the payment on testnet ...")
    tx_hash = send_payment(server, payer, seller.public_key, amount, req.memo)
    print(f"tx hash: {tx_hash}")
    print(f"explorer: https://stellar.expert/explorer/testnet/tx/{tx_hash}")

    print("\nreconciling via Horizon ...")
    for attempt in range(10):            # Horizon ingestion can lag a few s
        result = check_request(req.id)
        if result["match"]:
            break
        time.sleep(2)
    if not result["match"]:
        raise SystemExit("payment sent but not found by reconciliation yet; "
                         f"re-run: python3 paymemo.py check {req.id}")
    m = result["match"]
    print(f"PAID ✓ {m['paid_amount']} XLM from {m['from']}")
    print(f"matched tx: {m['tx_hash']}")
    return {"seller": seller.public_key, "payer": payer.public_key,
            "request_id": req.id, "memo": req.memo, "amount_xlm": amount,
            "tx_hash": tx_hash}


# ----------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("request", help="create a payment request")
    r.add_argument("--to", required=True, help="destination G... address")
    r.add_argument("--amount", required=True, help="amount in XLM")
    r.add_argument("--label", default="pay", help="e.g. invoice-001")

    c = sub.add_parser("check", help="reconcile a request against Horizon")
    c.add_argument("request_id")
    c.add_argument("--mainnet", action="store_true", help="read mainnet (read-only)")

    h = sub.add_parser("history", help="recent payments + memos for an account")
    h.add_argument("account")
    h.add_argument("--mainnet", action="store_true")
    h.add_argument("--limit", type=int, default=10)

    d = sub.add_parser("demo", help="full testnet demo (friendbot + payment + reconcile)")
    d.add_argument("--amount", default="2.5")
    d.add_argument("--label", default="invoice-001")

    args = p.parse_args(argv)

    if args.cmd == "request":
        req = create_request(args.to, args.amount, args.label)
        print(json.dumps(asdict(req), indent=2))
    elif args.cmd == "check":
        result = check_request(args.request_id, mainnet=args.mainnet)
        print(json.dumps(result, indent=2))
        return 0 if result["match"] else 1
    elif args.cmd == "history":
        server = horizon(args.mainnet)
        txs = (server.transactions().for_account(args.account)
               .order(desc=True).limit(args.limit).call())
        for tx in txs["_embedded"]["records"]:
            print(f"{tx['created_at']}  memo={tx.get('memo')!r:32}  {tx['hash']}")
    elif args.cmd == "demo":
        run_demo(args.amount, args.label)
    return 0


if __name__ == "__main__":
    sys.exit(main())
