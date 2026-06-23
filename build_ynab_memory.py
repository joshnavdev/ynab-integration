#!/usr/bin/env python3
"""
build_ynab_memory.py

Pulls your full YNAB transaction history and distills it into a compact
reference file (Markdown) that you paste into a Claude Project as knowledge.

The output gives Claude two things it needs to categorize screenshots the way
*you* would:
  1. A payee -> most-common-category lookup (your recurring habits).
  2. The full list of your real category names (so it never invents one).

Run this once to set up, then re-run every few weeks to refresh the memory.

Usage:
    export YNAB_TOKEN="your_personal_access_token"
    python build_ynab_memory.py
    # -> writes ynab_memory.md in the current folder

Get a token at: YNAB > Account Settings > Developer Settings > New Token
"""

import os
import sys
from collections import Counter, defaultdict

import requests
from dotenv import load_dotenv

load_dotenv()

BASE = "https://api.ynab.com/v1"
TOKEN = os.environ.get("YNAB_TOKEN")

if not TOKEN:
    sys.exit("Set YNAB_TOKEN in your environment or a .env file first.")

HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def get(path):
    """GET a YNAB endpoint and return the inner `data` object."""
    r = requests.get(f"{BASE}{path}", headers=HEADERS, timeout=30)
    if r.status_code == 429:
        sys.exit("Rate limited by YNAB (429). Wait an hour and re-run.")
    r.raise_for_status()
    return r.json()["data"]


def pick_budget():
    """Use the only budget, or let you choose if you have several."""
    budgets = get("/budgets")["budgets"]
    if len(budgets) == 1:
        return budgets[0]["id"], budgets[0]["name"]
    print("Your budgets:")
    for i, b in enumerate(budgets):
        print(f"  [{i}] {b['name']}")
    idx = int(input("Pick a number: "))
    return budgets[idx]["id"], budgets[idx]["name"]


def build_memory(budget_id):
    # Category list (skip hidden/deleted and internal groups like "Credit Card Payments")
    cat_data = get(f"/budgets/{budget_id}/categories")
    categories = []
    for group in cat_data["category_groups"]:
        if group.get("hidden") or group.get("deleted"):
            continue
        for c in group["categories"]:
            if c.get("hidden") or c.get("deleted"):
                continue
            categories.append(f"{group['name']} > {c['name']}")

    # Transactions -> count how often each payee maps to each category
    txns = get(f"/budgets/{budget_id}/transactions")["transactions"]
    payee_to_cats = defaultdict(Counter)
    for t in txns:
        # skip transfers and anything uncategorized
        if t.get("transfer_account_id") or not t.get("category_name"):
            continue
        payee = (t.get("payee_name") or "").strip()
        cat = t["category_name"].strip()
        if payee and cat and cat != "Uncategorized":
            payee_to_cats[payee][cat] += 1

    # Keep only the dominant category per payee, sorted by how many times you've used it
    lookup = {
        payee: counter.most_common(1)[0]
        for payee, counter in payee_to_cats.items()
    }
    ranked = sorted(lookup.items(), key=lambda kv: kv[1][1], reverse=True)
    return categories, ranked


def write_markdown(budget_name, categories, ranked, path="ynab_memory.md"):
    lines = [f"# YNAB memory for: {budget_name}\n"]
    lines.append("## My categories (only ever choose from this list)\n")
    for c in categories:
        lines.append(f"- {c}")
    lines.append("\n## Payee -> category history (how I usually categorize)\n")
    lines.append("Format: `payee` -> category  (times I've used it)\n")
    for payee, (cat, n) in ranked:
        lines.append(f"- `{payee}` -> {cat}  ({n})")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


def main():
    budget_id, budget_name = pick_budget()
    print(f"Building memory for '{budget_name}'...")
    categories, ranked = build_memory(budget_id)
    out = write_markdown(budget_name, categories, ranked)
    print(f"Done. {len(categories)} categories, {len(ranked)} known payees.")
    print(f"Wrote {out} — add this file to your Claude Project knowledge.")


if __name__ == "__main__":
    main()
