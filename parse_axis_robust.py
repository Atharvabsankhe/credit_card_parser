#!/usr/bin/env python3
"""
Final Robust Axis Bank Credit Card Statement Parser
Extracts exactly:
{
  "cardLast4": "7381",
  "statementDate": "17/09/2021 - 15/10/2021",
  "creditLimit": "132000.00",
  "totalDue": "78708.38",
  "dueDate": "04/11/2021"
}
"""

import re, json, sys
from pathlib import Path
import pdfplumber

def extract_text(pdf_path: Path) -> str:
    with pdfplumber.open(pdf_path) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    return text

def clean_amount(s):
    if not s: return None
    s = s.replace("Rs.", "").replace("₹", "").strip()
    s = re.sub(r"[^\d.]", "", s)
    return s or None

def extract_axis_fields(text: str):
    result = {
        "cardLast4": None,
        "statementDate": None,
        "creditLimit": None,
        "totalDue": None,
        "dueDate": None
    }

    lines = [l.strip() for l in text.splitlines() if l.strip()]

    # --- CARD LAST 4 ---
    for line in lines:
        if re.search(r"\*{4,}", line) or re.search(r"\d{6}\*+\d{4}", line):
            # e.g. 533467******7381
            m_last = re.search(r"(\d{4})\b", line)
            if m_last:
                result["cardLast4"] = m_last.group(1)
                break

    # --- STATEMENT PERIOD ---
    m_period = re.search(r"(\d{1,2}/\d{1,2}/\d{4})\s*[-–to]{1,4}\s*(\d{1,2}/\d{1,2}/\d{4})", text)
    if m_period:
        result["statementDate"] = f"{m_period.group(1)} - {m_period.group(2)}"

    # --- PAYMENT DUE DATE ---
    for i, line in enumerate(lines):
        if re.search(r"Payment\s+Due\s+Date", line, re.IGNORECASE):
            for j in range(i, min(i+3, len(lines))):
                m = re.search(r"(\d{1,2}/\d{1,2}/\d{4})", lines[j])
                if m:
                    result["dueDate"] = m.group(1)
                    break
            if result["dueDate"]:
                break

    # --- TOTAL PAYMENT DUE ---
    for i, line in enumerate(lines):
        if re.search(r"Total\s+Payment\s+Due", line, re.IGNORECASE):
            # The number may be on same or next line
            for j in range(i, min(i+3, len(lines))):
                m = re.search(r"([0-9]{1,3}(?:,[0-9]{3})*\.\d{2})", lines[j])
                if m:
                    result["totalDue"] = clean_amount(m.group(1))
                    break
            if result["totalDue"]:
                break

    # --- CREDIT LIMIT ---
    for i, line in enumerate(lines):
        if re.search(r"Credit\s+Limit", line, re.IGNORECASE):
            for j in range(i, min(i+3, len(lines))):
                m = re.search(r"([0-9]{1,3}(?:,[0-9]{3})*\.\d{2})", lines[j])
                if m:
                    result["creditLimit"] = clean_amount(m.group(1))
                    break
            if result["creditLimit"]:
                break

    return result

def main():
    if len(sys.argv) < 2:
        print("Usage: python3 parse_axis_final_full.py 'Credit-Card-Statement(Axis).pdf'")
        sys.exit(1)

    pdf_path = Path(sys.argv[1])
    if not pdf_path.exists():
        print("File not found:", pdf_path)
        sys.exit(1)

    text = extract_text(pdf_path)
    parsed = extract_axis_fields(text)
    print(json.dumps(parsed, indent=2))

    out = pdf_path.with_suffix(".axis.parsed.json")
    out.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    print(f"\n✅ Saved parsed data to: {out}")

if __name__ == "__main__":
    main()
