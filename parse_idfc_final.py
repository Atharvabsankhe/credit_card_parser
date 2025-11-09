#!/usr/bin/env python3
"""
parse_idfc_final.py

Robust IDFC credit-card statement parser that outputs exactly:
{
  "cardLast4": "<last4 or null>",
  "statementDate": "<range or null>",
  "creditLimit": "<digits only or null>",
  "totalDue": "<digits only or null>",
  "dueDate": "<dd/mm/yyyy or null>"
}

Usage:
  python3 parse_idfc_final.py /path/to/Credit-Card-Statement(IDFC).pdf
"""
import re, json, sys
from pathlib import Path

def extract_text(pdf_path: Path) -> str:
    try:
        import pdfplumber
    except ImportError:
        raise RuntimeError("Install pdfplumber: pip install pdfplumber")
    pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for p in pdf.pages:
            pages.append(p.extract_text() or "")
    return "\n".join(pages)

def find_statement_period(text):
    m = re.search(r"(\d{1,2}/\d{1,2}/\d{4})\s*[-–to]{1,4}\s*(\d{1,2}/\d{1,2}/\d{4})", text)
    return f"{m.group(1)} - {m.group(2)}" if m else None

def find_card_last4(text):
    # prefer explicit "Card Number" line
    m = re.search(r"Card\s*Number[:\s]*([^\n\r]+)", text, flags=re.IGNORECASE)
    if m:
        mm = re.search(r"(\d{4})\b", m.group(1))
        if mm:
            return mm.group(1)
    # fallback: masked token anywhere
    m2 = re.search(r"(\d{6}[\*\sXx]{2,}\d{4})", text)
    if m2:
        mm = re.search(r"(\d{4})\b", m2.group(1))
        if mm:
            return mm.group(1)
    return None

def find_due_date(lines, joined_text):
    date_re = r"\d{1,2}/\d{1,2}/\d{4}"
    for i, line in enumerate(lines):
        if re.search(r'Payment\s+Due\s+Date|Payment\s+Due', line, flags=re.IGNORECASE):
            block = " ".join(lines[i:i+4])
            m = re.search(date_re, block)
            if m: return m.group(0)
    m = re.search(r'Payment\s+Due\s+Date[^\d\r\n]{0,40}(' + date_re + r')', joined_text, flags=re.IGNORECASE)
    return m.group(1) if m else None

def find_total_due(lines, joined_text):
    money_re = r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)'
    for i, line in enumerate(lines):
        if re.search(r'Total\s+Amount\s+Due|Total\s+Payment\s+Due', line, flags=re.IGNORECASE):
            block = " ".join(lines[i:i+3])
            m = re.search(r'[r₹]\s*' + money_re, block)
            if m: return re.sub(r'[^\d.]', '', m.group(1))
            m2 = re.search(money_re, block)
            if m2: return re.sub(r'[^\d.]', '', m2.group(1))
    # fallback global search
    m3 = re.search(r'[r₹]\s*([0-9]{1,3}(?:,[0-9]{3})*\.\d{2})', joined_text)
    return re.sub(r'[^\d.]', '', m3.group(1)) if m3 else None

def find_credit_limit(lines, joined_text):
    """
    Robustly reconstruct credit-limit tokens that may be split by extraction.
    Strategy:
      - find the 'Credit Limit' heading block
      - tokenize and clean tokens
      - build candidate numbers (join small token + comma-token when needed)
      - choose the largest numeric candidate (heuristic for credit limit)
    """
    for i, line in enumerate(lines):
        if re.search(r'Credit\s+Limit', line, flags=re.IGNORECASE):
            block = " ".join(lines[i:i+4])
            toks = block.split()
            # keep digits, commas, dots, currency markers
            clean = [re.sub(r'[^0-9,.\u20B9r₹]', '', t) for t in toks]
            candidates = []
            for idx, t in enumerate(clean):
                if re.search(r'\d', t):
                    token = re.sub(r'^[r₹]+', '', t)
                    if re.search(r'\d+,\d{3}', token) or re.search(r'\d+\.\d{2}$', token):
                        candidates.append(token)
                    else:
                        # if small token followed by comma-token, join them: e.g. '1' + '81,000' -> '1,81,000'
                        if idx+1 < len(clean):
                            nxt = re.sub(r'^[r₹]+', '', clean[idx+1])
                            if re.search(r'\d+,\d{3}', nxt) and re.fullmatch(r'\d{1,3}', token):
                                joined = token + ',' + nxt
                                candidates.append(joined)
            # fallback - extract any comma-containing numbers in block
            if not candidates:
                nums = re.findall(r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', block)
                candidates.extend(nums)
            # normalize and pick largest
            numeric_candidates = []
            for c in candidates:
                try:
                    val = float(re.sub(r'[^\d.]', '', c))
                    numeric_candidates.append((c, val))
                except:
                    continue
            if numeric_candidates:
                chosen = max(numeric_candidates, key=lambda x: x[1])
                return re.sub(r'[^\d.]', '', chosen[0])
    # last fallback: first currency-like occurrence in text
    m_any = re.search(r'[r₹]\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', joined_text)
    return re.sub(r'[^\d.]', '', m_any.group(1)) if m_any else None

def parse_idfc(pdf_path: Path):
    text = extract_text(pdf_path)
    lines = [l for l in text.splitlines() if l.strip()]
    joined = "\n".join(lines)

    parsed = {
        "cardLast4": find_card_last4(joined),
        "statementDate": find_statement_period(joined),
        "creditLimit": find_credit_limit(lines, joined),
        "totalDue": find_total_due(lines, joined),
        "dueDate": find_due_date(lines, joined)
    }
    return parsed

def main():
    if len(sys.argv) < 2:
        print("Usage: python3 parse_idfc_final.py /path/to/Credit-Card-Statement(IDFC).pdf")
        sys.exit(1)
    pdf_path = Path(sys.argv[1])
    if not pdf_path.exists():
        print("File not found:", pdf_path); sys.exit(1)

    parsed = parse_idfc(pdf_path)
    print(json.dumps(parsed, indent=2))
    out_path = pdf_path.with_suffix(".idfc.parsed.json")
    out_path.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    print("Saved parsed JSON ->", out_path)

if __name__ == "__main__":
    main()
