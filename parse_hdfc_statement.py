#!/usr/bin/env python3
"""
HDFC credit-card statement parser (text-PDF).
Produces JSON:
{
  "cardLast4": "...",
  "statementDate": "...",
  "creditLimit": "...",
  "totalDue": "...",
  "dueDate": "..."
}

Usage:
  python parse_hdfc_statement.py /path/to/credit-card-statement(HDFC).pdf
"""

import sys
import re
import json
from pathlib import Path

# ---------------------------
# Configuration
# ---------------------------
SHOW_RAW_PREVIEW = True   # show first N chars of extracted text
RAW_PREVIEW_CHARS = 1600

# ---------------------------
# Utilities / Debugging
# ---------------------------
def debug(msg):
    print(f"[DEBUG] {msg}")

def extract_text_from_pdf(pdf_path: Path) -> str:
    try:
        import pdfplumber
    except ImportError:
        raise RuntimeError("Missing dependency: install pdfplumber (pip install pdfplumber)")
    debug(f"Opening PDF: {pdf_path}")
    text_pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages):
            txt = page.extract_text() or ""
            debug(f"Page {i+1} extracted length: {len(txt)} chars")
            text_pages.append(txt)
    full_text = "\n".join(text_pages)
    debug(f"Total extracted text length: {len(full_text)} chars")
    return full_text

def clean_amount(s):
    if not s:
        return None
    s = str(s)
    s = s.replace("Rs.", "").replace("₹", "").replace(",", "").strip()
    m = re.search(r"(-?\d+(?:\.\d+)?)", s)
    return m.group(1) if m else s

def first_match(patterns, text):
    for p in patterns:
        m = re.search(p, text, flags=re.IGNORECASE)
        if m:
            # return first non-empty capture group or entire match
            groups = m.groups()
            if groups:
                for g in groups[::-1]:  # check last groups first (prefer last4-like)
                    if g and g.strip():
                        return g.strip()
            return m.group(0).strip()
    return None

# ---------------------------
# New robust card-last4 extraction
# ---------------------------
def find_card_last4(text: str):
    """
    Return only the last-4 digits of the card number if found, otherwise None.
    Strategy:
      - look for labeled lines: Card No, Card Number, Credit Card Number, Card Number
      - prefer masked formats (XXXX, X, *), contiguous masked tokens, or long masked tokens
      - fallback: any masked token pattern anywhere
      - final fallback: the last 4-digit group within the top area (avoids page/year picks)
    """
    # 1) labeled lines with masked or numeric tokens
    label_patterns = [
        r'(Card\s*(?:No|Number|#)[:\s]*([0-9Xx\*\s-]{8,}))',
        r'(Credit\s+Card\s*(?:No|Number)[:\s]*([0-9Xx\*\s-]{8,}))',
    ]
    for p in label_patterns:
        m = re.search(p, text, flags=re.IGNORECASE)
        if m:
            segment = m.group(1)
            # find all 4-digit groups on that segment; pick the last one
            groups = re.findall(r'\d{4}', segment)
            if groups:
                return groups[-1]

    # 2) explicit masked patterns (anywhere)
    masked_patterns = [
        r'\d{4}[\s\-]*[Xx\*]{2,}\s*[Xx\*]*\s*\d{4}',       # 5239 XXXX XXXX 3458 or 5239XXXXXXX3458
        r'\d{6}[\*\sXx]{2,}\d{4}',                        # 523467******7381
        r'[Xx\*]{4,}\s*\d{4}',                            # XXXX 3458
        r'\d{4}\s+[Xx\*]{2,}\s+[Xx\*]{2,}\s+(\d{4})'      # patterns with spaces
    ]
    for p in masked_patterns:
        m = re.search(p, text)
        if m:
            # if capture present
            groups = re.findall(r'\d{4}', m.group(0))
            if groups:
                return groups[-1]

    # 3) look for a long digit token (12-16 digits) and return last 4
    m_long = re.search(r'(\d{12,16})', text)
    if m_long:
        return m_long.group(1)[-4:]

    # 4) fallback: take last 4-digit group appearing in the first ~5000 chars (top area)
    top_area = text[:5000]
    groups = re.findall(r'\d{4}', top_area)
    # try to avoid picking a year (2000-2099) — pick last 4-digit not in 2000-2099
    for g in reversed(groups):
        try:
            val = int(g)
            if not (2000 <= val <= 2099):
                return g
        except:
            continue
    # if nothing else, return last group if exists
    if groups:
        return groups[-1]
    return None

# ---------------------------
# HDFC-specific extraction
# ---------------------------
def extract_hdfc_fields(text: str):
    debug("Starting HDFC-specific extraction")

    # card last 4 (use robust helper)
    card_last4 = find_card_last4(text)
    debug(f"cardLast4 raw -> {card_last4}")

    # statement date
    statement_date = first_match([
        r"Statement\s+Period[:\s]*([0-9]{1,2}\/[0-9]{1,2}\/[0-9]{2,4}\s*-\s*[0-9]{1,2}\/[0-9]{1,2}\/[0-9]{2,4})",
        r"Statement\s+Date[:\s]*([0-9]{1,2}\/[0-9]{1,2}\/[0-9]{2,4})",
    ], text)
    debug(f"statementDate raw -> {statement_date}")

    # CREDIT LIMIT: scan the "Credit Limit" line and near lines for numeric
    def find_credit_limit(t):
        lines = t.splitlines()
        for i, line in enumerate(lines):
            if re.search(r'Credit\s+Limit', line, flags=re.IGNORECASE):
                debug(f"Found 'Credit Limit' on line {i+1}: {line.strip()[:120]}")
                # try number in same line
                m = re.search(r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', line)
                if m:
                    return m.group(1)
                # else try next 2 lines
                for j in (1,2):
                    if i+j < len(lines):
                        m2 = re.search(r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', lines[i+j])
                        if m2:
                            debug(f"Found numeric near Credit Limit on line {i+1+j}: {lines[i+1+j].strip()[:120]}")
                            return m2.group(1)
        # fallback: "Available Credit Limit"
        m = re.search(r'Available\s+Credit\s+Limit[^\d\n]*([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', t, flags=re.IGNORECASE)
        if m:
            return m.group(1)
        # last fallback: nearest numeric to keyword position
        pos = t.lower().find('credit limit')
        if pos != -1:
            nums = list(re.finditer(r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', t))
            if nums:
                best = min(nums, key=lambda m: abs(m.start()-pos))
                return best.group(1)
        return None

    credit_limit_raw = find_credit_limit(text)
    debug(f"creditLimit raw -> {credit_limit_raw}")
    credit_limit = clean_amount(credit_limit_raw)

    # TOTAL DUE and DUE DATE
    def find_due_and_total(t):
        p = re.compile(r"(Payment\s+Due\s+Date[\s\S]{0,80}?Total\s+Dues[\s\S]{0,80}?Minimum\s+Amount\s+Due)[\r\n\s]*([0-9]{1,2}/[0-9]{1,2}/[0-9]{4})\s+([0-9,]+\.\d{2})", re.IGNORECASE)
        m = p.search(t)
        if m:
            debug("Matched strict header -> captured due date and total dues")
            return m.group(2), m.group(3)
        # fallback: date followed by two amounts on same line
        p2 = re.compile(r"([0-9]{1,2}/[0-9]{1,2}/[0-9]{4})\s+([0-9,]+\.\d{2})\s+([0-9,]+\.\d{2})")
        m2 = p2.search(t)
        if m2:
            debug("Matched fallback: date + two amounts on same line")
            return m2.group(1), m2.group(2)
        # wider fallback: date then nearest amount within 40 chars
        p3 = re.compile(r"([0-9]{1,2}/[0-9]{1,2}/[0-9]{4}).{0,40}?([0-9,]+\.\d{2})", re.IGNORECASE | re.DOTALL)
        m3 = p3.search(t)
        if m3:
            debug("Matched wide fallback: date + nearest amount")
            return m3.group(1), m3.group(2)
        return None, None

    due_date_raw, total_due_raw = find_due_and_total(text)
    debug(f"dueDate raw -> {due_date_raw}")
    debug(f"totalDue raw -> {total_due_raw}")
    total_due = clean_amount(total_due_raw)

    parsed = {
        "cardLast4": card_last4,
        "statementDate": statement_date,
        "creditLimit": credit_limit,
        "totalDue": total_due,
        "dueDate": due_date_raw
    }

    debug("HDFC extraction complete")
    return parsed

# ---------------------------
# CLI + main
# ---------------------------
def main():
    if len(sys.argv) < 2:
        print("Usage: python parse_hdfc_statement.py <path-to-hdfc-pdf>")
        sys.exit(1)
    pdf_path = Path(sys.argv[1])
    if not pdf_path.exists():
        print("File does not exist:", pdf_path)
        sys.exit(1)

    text = extract_text_from_pdf(pdf_path)
    if SHOW_RAW_PREVIEW:
        debug("----- RAW TEXT PREVIEW START -----")
        print(text[:RAW_PREVIEW_CHARS])
        debug("----- RAW TEXT PREVIEW END -------")

    result = extract_hdfc_fields(text)

    # print final JSON and save to file next to PDF
    out_json = json.dumps(result, indent=2)
    print("\nFinal parsed JSON:")
    print(out_json)

    out_path = pdf_path.with_suffix(".hdfc.parsed.json")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(out_json)
    debug(f"Saved parsed JSON to: {out_path}")

if __name__ == "__main__":
    main()
