"""Unit tests for PayMemo's pure logic (no network). Run: python3 -m pytest -q
or without pytest: python3 test_paymemo.py"""
import urllib.parse

from paymemo import amount_matches, make_memo, sep7_pay_uri


def test_memo_fits_stellar_limit():
    for label in ["invoice-001", "a very long label with spaces!!!", "", "账单"]:
        memo = make_memo(label)
        assert len(memo.encode()) <= 28, memo
        assert memo.startswith("PM-")


def test_memo_unique_per_request():
    assert make_memo("invoice-001") != make_memo("invoice-001")


def test_sep7_uri_roundtrip():
    uri = sep7_pay_uri("GABC", "2.5", "PM-invoice-001-ab12")
    assert uri.startswith("web+stellar:pay?")
    q = dict(urllib.parse.parse_qsl(uri.split("?", 1)[1]))
    assert q == {"destination": "GABC", "amount": "2.5",
                 "memo": "PM-invoice-001-ab12", "memo_type": "MEMO_TEXT"}


def test_amount_matches():
    assert amount_matches("2.5000000", "2.5")       # exact
    assert amount_matches("3", "2.5")               # overpay settles
    assert not amount_matches("0.0000001", "2.5")   # memo-copy dust attack
    assert not amount_matches("junk", "2.5")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
    print("all tests passed")
