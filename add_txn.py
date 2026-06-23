#!/usr/bin/env python3
"""
add_txn.py

Reads the JSON array that Claude produces from your screenshots and creates the
transactions in YNAB. You pick the target account interactively (only cash and
credit accounts are shown; closed, tracking, and loan accounts are hidden).

Safety first: runs in DRY-RUN mode by default. It shows what *would* be sent and
posts nothing. Add --commit to actually create the transactions.

Usage:
    export YNAB_TOKEN="your_personal_access_token"

    python add_txn.py txns.json            # dry run
    python add_txn.py txns.json --commit    # actually creates them

Notes for your setup:
  - Amounts are PEN and already in budget currency — no conversion.
  - The JSON no longer carries an account; you choose it once when you run this,
    and it's applied to every transaction in the file.
  - Rows with amount == null are skipped.
  - Rows with category == null are created WITHOUT a category (assign later in
    YNAB), unless you pass --skip-uncategorized.
  - "outflow" -> negative milliunits, "inflow" -> positive.
"""

import argparse
import json
import os
import sys

import requests
from dotenv import load_dotenv

load_dotenv()

BASE = "https://api.ynab.com/v1"
TOKEN = os.environ.get("YNAB_TOKEN")

if not TOKEN:
    sys.exit("Set YNAB_TOKEN in your environment or a .env file first.")

HEADERS = {"Authorization": f"Bearer {TOKEN}"}

# YNAB account types we want to offer: cash-like + credit. Everything else
# (loans, mortgages, tracking assets/liabilities) is hidden.
ALLOWED_TYPES = {"checking", "savings", "cash", "creditCard", "lineOfCredit"}


def get(path):
    r = requests.get(f"{BASE}{path}", headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()["data"]


def pick_budget():
    budgets = get("/budgets")["budgets"]
    if len(budgets) == 1:
        return budgets[0]["id"]
    print("Your budgets:")
    for i, b in enumerate(budgets):
        print(f"  [{i}] {b['name']}")
    return budgets[int(input("Pick a budget number: "))]["id"]


def pick_account(budget_id):
    """List cash + credit accounts and let the user choose one."""
    accounts = [
        a for a in get(f"/budgets/{budget_id}/accounts")["accounts"]
        if not a["deleted"]
        and not a["closed"]
        and a.get("on_budget", True)          # hides tracking accounts
        and a.get("type") in ALLOWED_TYPES    # hides loans / other
    ]
    if not accounts:
        sys.exit("No cash or credit accounts found.")

    accounts.sort(key=lambda a: a["name"].lower())
    print("\nWhich account should these transactions go to?")
    for i, a in enumerate(accounts):
        bal = a["balance"] / 1000
        print(f"  [{i}] {a['name']:<24} ({a['type']:<10}) balance {bal:>10.2f}")
    idx = int(input("Pick an account number: "))
    chosen = accounts[idx]
    print(f"Using account: {chosen['name']}\n")
    return chosen["id"]


def load_categories(budget_id):
    categories = {}
    for group in get(f"/budgets/{budget_id}/categories")["category_groups"]:
        for c in group["categories"]:
            if not c["hidden"] and not c["deleted"]:
                categories[c["name"].strip().lower()] = c["id"]
    return categories


def to_milliunits(amount, direction):
    cents = round(float(amount) * 1000)
    return -cents if direction == "outflow" else cents


def build_payload(txns, account_id, categories, skip_uncat):
    out, skipped = [], []
    for t in txns:
        if t.get("amount") is None:
            continue

        cat_name = (t.get("category") or "").strip().lower()
        cat_name = "" if cat_name == "split" else cat_name # To avoid SKIP split categories
        cat_id = categories.get(cat_name) if cat_name else None
        if cat_name and not cat_id:
            skipped.append((t, f"category '{t.get('category')}' not found in YNAB"))
            continue
        if cat_id is None and skip_uncat:
            skipped.append((t, "no category and --skip-uncategorized set"))
            continue

        out.append({
            "account_id": account_id,
            "date": t.get("date"),
            "payee_name": t.get("payee"),
            "amount": to_milliunits(t["amount"], t.get("direction", "outflow")),
            "category_id": cat_id,
            "memo": t.get("note") or None,
            "cleared": "uncleared",
            "approved": False,
        })
    return out, skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("json_file", help="file with the JSON array from Claude")
    ap.add_argument("--commit", action="store_true", help="actually create txns")
    ap.add_argument("--skip-uncategorized", action="store_true",
                    help="don't post rows that have no category")
    args = ap.parse_args()

    with open(args.json_file, encoding="utf-8") as f:
        txns = json.load(f)
    if not isinstance(txns, list):
        sys.exit("Expected a JSON array.")

    budget_id = pick_budget()
    account_id = pick_account(budget_id)
    categories = load_categories(budget_id)

    payload, skipped = build_payload(txns, account_id, categories, args.skip_uncategorized)

    for p in payload:
        if not p["date"]:
            skipped.append((p, "missing date — YNAB requires a date; fill it in"))
    payload = [p for p in payload if p["date"]]

    print(f"{len(payload)} transaction(s) ready, {len(skipped)} skipped.\n")
    for p in payload:
        soles = p["amount"] / 1000
        print(f"  {p['date']}  {p['payee_name']:<20} {soles:>9.2f}  "
              f"{'(uncategorized)' if not p['category_id'] else ''}")
    for t, why in skipped:
        name = t.get("payee") or t.get("payee_name") or "?"
        print(f"  SKIP  {name:<20} -- {why}")

    if not args.commit:
        print("\nDRY RUN. Nothing sent. Re-run with --commit to create these.")
        return
    if not payload:
        print("\nNothing to send.")
        return

    r = requests.post(
        f"{BASE}/budgets/{budget_id}/transactions",
        headers=HEADERS,
        json={"transactions": payload},
        timeout=30,
    )
    if r.status_code in (200, 201):
        created = r.json()["data"].get("transactions", [])
        print(f"\nCreated {len(created)} transaction(s) in YNAB.")
    else:
        print(f"\nYNAB error {r.status_code}: {r.text}")


if __name__ == "__main__":
    main()