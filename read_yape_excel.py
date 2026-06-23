#!/usr/bin/env python3
"""
read_yape_excel.py

Reads a YAPE "Reporte de Transacciones" Excel export and produces the same JSON
array that add_txn.py consumes. Category is resolved from your ynab_memory.md
(exact match first, then a first-name partial match), so recurring payees get
auto-categorized; anything unknown is left as null for you to fix.

Columns are read BY INDEX (labels are ignored):
    0  Tipo de Transacción : "PAGASTE" -> outflow, "TE PAGÓ" -> inflow
    1  Origen              : counterparty for inflows
    2  Destino             : counterparty for outflows
    3  Monto               : amount
    4  Mensaje             : memo -> used as payee when present
    5  Fecha de operación  : date (dd/mm/yyyy hh:mm:ss)

Payee rule (matches your screenshot processor):
    - if Mensaje (memo) is present, use it as the payee
    - else use the counterparty: Destino for outflow, Origen for inflow

Usage:
    python read_yape_excel.py ReporteTransacciones.xlsx
    python read_yape_excel.py ReporteTransacciones.xlsx -o txns.json -m ynab_memory.md

Then review txns.json and push it with:
    python add_txn.py txns.json --commit
"""

import argparse
import json
import re
import sys
from datetime import datetime

import pandas as pd

PAID_OUT = "PAGASTE"     # you paid -> outflow
PAID_IN = "TE PAGÓ"      # someone paid you -> inflow


def load_memory(path):
    """Parse ynab_memory.md -> {payee_lower: category} and a set of valid categories."""
    payee_to_cat, categories = {}, set()
    line_re = re.compile(r"^- `(.+?)` -> (.+?)\s*\(\d+\)\s*$")
    cat_re = re.compile(r"^- (.+ > .+)$")
    section = None
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if line.startswith("## My categories"):
                    section = "cats"; continue
                if line.startswith("## Payee"):
                    section = "payees"; continue
                if section == "cats":
                    m = cat_re.match(line)
                    if m:
                        # store the leaf name (after " > ") since that's what we output
                        categories.add(m.group(1).split(" > ", 1)[1].strip())
                elif section == "payees":
                    m = line_re.match(line)
                    if m:
                        payee_to_cat[m.group(1).strip().lower()] = m.group(2).strip()
    except FileNotFoundError:
        print(f"Warning: {path} not found — every category will be null.", file=sys.stderr)
    return payee_to_cat, categories


def resolve_category(payee, memo, payee_to_cat):
    """Return (category, confidence). Try memo, then payee; exact then first-name partial."""
    for text in (memo, payee):
        if not text:
            continue
        key = text.strip().lower()
        if key in payee_to_cat:                      # exact match
            return payee_to_cat[key], "high"
    # partial: match the first token (e.g. "Violeta Tin" -> "violeta")
    for text in (memo, payee):
        if not text:
            continue
        first = text.strip().lower().split()[0]
        if first in payee_to_cat:
            return payee_to_cat[first], "low"
    return None, "low"


def parse_date(value):
    """'31/05/2026 00:43:12' -> '2026-05-31'. Returns None if unparseable."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    s = str(value).strip().split()[0]               # drop the time part
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def clean_name(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value).strip().rstrip("*").strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("excel_file", help="YAPE Reporte de Transacciones .xlsx")
    ap.add_argument("-o", "--out", default="txns.json", help="output JSON file")
    ap.add_argument("-m", "--memory", default="ynab_memory.md", help="path to ynab_memory.md")
    args = ap.parse_args()

    payee_to_cat, _ = load_memory(args.memory)
    df = pd.read_excel(args.excel_file, header=None)

    txns = []
    for _, row in df.iterrows():
        kind = str(row[0]).strip()
        if kind not in (PAID_OUT, PAID_IN):
            continue                                 # skip title/header/blank rows

        direction = "inflow" if kind == PAID_IN else "outflow"
        memo = clean_name(row[4])
        counterparty = clean_name(row[1] if direction == "inflow" else row[2])
        payee = memo if memo else counterparty

        amount = row[3]
        if amount is None or (isinstance(amount, float) and pd.isna(amount)):
            continue                                 # drop null amounts silently
        amount = round(float(amount), 2)

        category, confidence = resolve_category(payee, memo, payee_to_cat)

        note = "" if category else "No category match in memory — please set."
        txns.append({
            "date": parse_date(row[5]),
            "payee": payee,
            "amount": amount,
            "direction": direction,
            "category": category,
            "confidence": confidence,
            "note": note,
        })

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(txns, f, ensure_ascii=False, indent=2)

    matched = sum(1 for t in txns if t["category"])
    print(f"Parsed {len(txns)} transactions -> {args.out}")
    print(f"  {matched} auto-categorized, {len(txns) - matched} left null.")
    print(f"Review {args.out}, then: python add_txn.py {args.out} --commit")


if __name__ == "__main__":
    main()