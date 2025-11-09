#!/usr/bin/env python3
"""
parse_icici_final_v2.py

Improved ICICI parser: supports Payment Due Date in "Month D, YYYY" form
and returns five keys:
cardLast4, statementDate, creditLimit, totalDue, dueDate (dd/mm/yyyy or null)

Usage:
  python3 parse_icici_final_v2.py "./CreditCardStatement(ICICI).pdf" [--debug]
"""
import re, json, sys, argparse
from pathlib import Path

MONTH_MAP = {
    'jan':'01','january':'01','feb':'02','february':'02','mar':'03','march':'03',
    'apr':'04','april':'04','may':'05','jun':'06','june':'06','jul':'07','july':'07',
    'aug':'08','august':'08','sep':'09','sept':'09','september':'09','oct':'10','october':'10',
    'nov':'11','november':'11','dec':'12','december':'12'
}

def extract_text(pdf_path: Path) -> str:
    try:
        import pdfplumber
    except ImportError:
        raise RuntimeError("Install pdfplumber: pip install pdfplumber")
    pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for p in pdf.pages:
            txt = p.extract_text() or ""
            pages.append("\n".join(line.strip() for line in txt.splitlines()))
    return "\n\n".join(pages)

def clean_num(tok):
    if not tok: return None
    s = re.sub(r"[^\d.]", "", tok)
    return s if s else None

def fmt_amount(tok):
    s = clean_num(tok)
    if not s: return None
    try:
        return f"{float(s):.2f}"
    except:
        return s

def parse_month_day_year(s):
    """Parse 'September 5, 2022' or 'Sep 5 2022' -> '05/09/2022' or None"""
    s = s.strip()
    # common patterns: 'September 5, 2022' or 'Sep 5 2022' or 'Sept 5,2022'
    m = re.search(r'([A-Za-z]{3,9})\s+(\d{1,2}),?\s*[, ]\s*(\d{4})', s)
    if not m:
        m = re.search(r'([A-Za-z]{3,9})\s+(\d{1,2})\s+(\d{4})', s)
    if not m:
        return None
    mon = m.group(1).lower()
    day = int(m.group(2))
    year = m.group(3)
    mm = MONTH_MAP.get(mon[:3], MONTH_MAP.get(mon))
    if not mm:
        # try lowercase full
        mm = MONTH_MAP.get(mon)
    if not mm:
        return None
    return f"{day:02d}/{mm}/{year}"

def find_masked_card(joined, lines):
    m = re.search(r'(\d{4}[Xx\*]{4,}\d{4}|\d{6}[\*\sXx]{2,}\d{4})', joined)
    if m:
        mm = re.search(r'(\d{4})\b', m.group(0))
        if mm:
            return mm.group(1)
    m2 = re.search(r'Card\s*(?:No|Number|#)[:\s]*([^\n\r]+)', joined, flags=re.IGNORECASE)
    if m2:
        mm = re.search(r'(\d{4})\b', m2.group(1))
        if mm: return mm.group(1)
    for line in lines[:120]:
        m4 = re.findall(r'\d{4}', line)
        if m4:
            for c in reversed(m4):
                if not (2000 <= int(c) <= 2099): return c
    return None

def find_statement_period(joined):
    # month-name range first
    m = re.search(r'([A-Za-z]{3,9})\s+(\d{1,2}),?\s*(\d{4})\s*(?:to|-|–)\s*([A-Za-z]{3,9})\s+(\d{1,2}),?\s*(\d{4})', joined)
    if m:
        d1 = int(m.group(2)); y1 = m.group(3); mon1 = MONTH_MAP.get(m.group(1)[:3].lower(), MONTH_MAP.get(m.group(1).lower()))
        d2 = int(m.group(5)); y2 = m.group(6); mon2 = MONTH_MAP.get(m.group(4)[:3].lower(), MONTH_MAP.get(m.group(4).lower()))
        if mon1 and mon2:
            return f"{d1:02d}/{mon1}/{y1} - {d2:02d}/{mon2}/{y2}"
    # numeric dd/mm/yyyy - dd/mm/yyyy
    m2 = re.search(r'(\d{1,2}/\d{1,2}/\d{4})\s*(?:to|-|–)\s*(\d{1,2}/\d{1,2}/\d{4})', joined)
    if m2:
        return f"{m2.group(1)} - {m2.group(2)}"
    # fallback: 'Statement period: ...' capture then rerun
    m3 = re.search(r'Statement\s*period[:\s]*([^\n\r]+)', joined, flags=re.IGNORECASE)
    if m3:
        sub = m3.group(1)
        # try month-name parse
        mm = re.search(r'([A-Za-z]{3,9})\s+(\d{1,2}),?\s*(\d{4})\s*(?:to|-|–)\s*([A-Za-z]{3,9})\s+(\d{1,2}),?\s*(\d{4})', sub)
        if mm:
            d1 = int(mm.group(2)); y1 = mm.group(3); mon1 = MONTH_MAP.get(mm.group(1)[:3].lower())
            d2 = int(mm.group(5)); y2 = mm.group(6); mon2 = MONTH_MAP.get(mm.group(4)[:3].lower())
            if mon1 and mon2:
                return f"{d1:02d}/{mon1}/{y1} - {d2:02d}/{mon2}/{y2}"
    return None

def find_summary_block(lines, joined, debug=False):
    for i, line in enumerate(lines[:400]):
        if re.search(r'STATEMENT\s+SUMMARY', line, flags=re.IGNORECASE):
            start = i+1; end = min(len(lines), start+14)
            block = lines[start:end]
            if debug:
                print("[debug] STATEMENT_SUMMARY block lines:")
                for idx, ln in enumerate(block, start=start):
                    print(f"{idx:03d}: {ln}")
            return block
    return lines[:40]

def extract_numbers_from(block_lines):
    j = " ".join(block_lines)
    return re.findall(r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', j)

def find_total_due_and_credit(block_lines, joined, debug=False):
    # Prefer local labeled matches inside block
    joined_block = " ".join(block_lines)
    # total amount due label look
    total = None
    # match 'Total Amount due' label (any case)
    for i, ln in enumerate(block_lines):
        if re.search(r'Total\s+Amount\s+due|Total\s+Amount\s+Due|Total\s+Amount', ln, flags=re.IGNORECASE):
            # try same line number in the original doc for number
            # check ln then next lines
            for j in range(i, min(i+5, len(block_lines))):
                m = re.search(r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', block_lines[j])
                if m:
                    total = fmt_amount(m.group(1)); break
            if total: break
    # if not found, search joined_block for the common total number placeholder
    if not total:
        m_any = re.search(r'Total\s+Amount\s+due[^\d\r\n]{0,40}([0-9,]+\.\d{2})', joined, flags=re.IGNORECASE)
        if m_any:
            total = fmt_amount(m_any.group(1))
    # if still not found, pick the largest candidate in block_lines (exclude tiny values)
    nums = extract_numbers_from(block_lines)
    cand = None
    if nums:
        # convert to floats and sort descending
        vals = [(n, float(re.sub(r'[^\d.]', '', n))) for n in nums]
        vals.sort(key=lambda x: x[1], reverse=True)
        for n, v in vals:
            if v >= 10:  # exclude tiny amounts
                cand = fmt_amount(n); break
        if not total and cand:
            total = cand

    # credit limit: find header 'Credit Limit' in block and then pick nearest number
    credit = None
    for i, ln in enumerate(block_lines):
        if re.search(r'Credit\s+Limit', ln, flags=re.IGNORECASE):
            # numbers in next few lines
            for j in range(i, min(i+6, len(block_lines))):
                m2 = re.search(r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', block_lines[j])
                if m2:
                    candidate = fmt_amount(m2.group(1))
                    # sanity: credit limit usually >= 1000
                    try:
                        if float(candidate) >= 1000:
                            credit = candidate
                            break
                    except:
                        credit = candidate
            if credit: break
    # fallback: document-level search for Credit Limit
    if not credit:
        mcl = re.search(r'Credit\s+Limit[^\d\r\n]{0,80}([0-9,]+\.\d{2}|[0-9,]+)', joined, flags=re.IGNORECASE)
        if mcl:
            credit = fmt_amount(mcl.group(1))
    return total, credit

def find_payment_due_date(joined, lines, debug=False):
    # 1) direct dd/mm/yyyy pattern near Payment Due header
    for i, ln in enumerate(lines[:300]):
        if re.search(r'Payment\s+Due\s+Date|Payment\s+Due', ln, flags=re.IGNORECASE):
            # check same and next few lines
            block = " ".join(lines[i:i+6])
            # look for dd/mm/yyyy
            m1 = re.search(r'(\d{1,2}/\d{1,2}/\d{4})', block)
            if m1:
                return m1.group(1)
            # look for Month D, YYYY
            m2 = re.search(r'([A-Za-z]{3,9}\s+\d{1,2},?\s*,?\s*\d{4})', block)
            if m2:
                parsed = parse_month_day_year(m2.group(1))
                if parsed: return parsed
            # also check next 6 lines individually for month-date pattern
            for j in range(i+1, min(i+8, len(lines))):
                m3 = re.search(r'(\d{1,2}/\d{1,2}/\d{4})', lines[j])
                if m3: return m3.group(1)
                m4 = re.search(r'([A-Za-z]{3,9}\s+\d{1,2},?\s*,?\s*\d{4})', lines[j])
                if m4:
                    parsed = parse_month_day_year(m4.group(1))
                    if parsed: return parsed
    # 2) global search for 'Payment Due Date' label
    m = re.search(r'Payment\s+Due\s+Date[^\n\r]{0,80}([A-Za-z]{3,9}\s+\d{1,2},?\s*,?\s*\d{4}|\d{1,2}/\d{1,2}/\d{4})', joined, flags=re.IGNORECASE)
    if m:
        token = m.group(1)
        if re.search(r'\d/\d/\d', token):
            return token
        parsed = parse_month_day_year(token)
        if parsed: return parsed
    # final fallback: check entire doc for MonthName day, year next to 'Payment'
    m2 = re.search(r'Payment[^\n\r]{0,50}([A-Za-z]{3,9}\s+\d{1,2},?\s*,?\s*\d{4})', joined, flags=re.IGNORECASE)
    if m2:
        p = parse_month_day_year(m2.group(1))
        if p: return p
    return None

def parse_icici(pdf_path: Path, debug=False):
    joined = extract_text(pdf_path)
    lines = [l for l in joined.splitlines() if l.strip()]
    if debug:
        print("[debug] TOP 120 lines preview:")
        for i, ln in enumerate(lines[:120]):
            print(f"{i:03d}: {ln}")
        print("---- end preview ----\n")

    card = find_masked_card(joined, lines)
    statement = find_statement_period(joined)
    block = find_summary_block(lines, joined, debug=debug)
    total_due, credit_limit = find_total_due_and_credit(block, joined, debug=debug)
    due_date = find_payment_due_date(joined, lines, debug=debug)

    result = {
        "cardLast4": card,
        "statementDate": statement,
        "creditLimit": credit_limit,
        "totalDue": total_due,
        "dueDate": due_date
    }
    return result

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", help="path to ICICI statement PDF")
    ap.add_argument("--debug", action="store_true", help="show debug")
    args = ap.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        print("File not found:", pdf_path); sys.exit(1)

    parsed = parse_icici(pdf_path, debug=args.debug)
    print(json.dumps(parsed, indent=2))
    out = pdf_path.with_suffix(".icici.parsed.json")
    out.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    if args.debug:
        print("[debug] saved ->", out)
    else:
        print("Saved parsed JSON ->", out)

if __name__ == "__main__":
    main()
