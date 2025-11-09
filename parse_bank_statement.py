#!/usr/bin/env python3
"""
parse_bank_statement.py

Unified parser for multiple Indian credit-card statement PDFs:
hdfc, axis, idfc, rbl, icici

Usage:
  python3 parse_bank_statement.py /path/to/statement.pdf --bank rbl --debug

If --bank omitted, script attempts to autodetect bank by keywords.
Outputs JSON with keys:
  cardLast4, statementDate, creditLimit, totalDue, dueDate
"""

from pathlib import Path
import re, json, sys, argparse

# ---------------------------
# Helpers
# ---------------------------
def load_text(pdf_path: Path):
    try:
        import pdfplumber
    except ImportError:
        raise RuntimeError("Install pdfplumber: pip install pdfplumber")
    pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for p in pdf.pages:
            txt = p.extract_text() or ""
            pages.append("\n".join(line.strip() for line in txt.splitlines()))
    return "\n".join(pages)

def fmt_amount_raw(tok):
    if not tok: return None
    s = re.sub(r'[^\d.]', '', str(tok))
    try:
        return f"{float(s):.2f}"
    except:
        return s or None

def find_last4_masked(text):
    """
    Common helper: prefer masked card tokens, labeled card lines, or last 4 in top area.
    """
    # labeled lines (Card No / Card Number / Credit Card Number)
    m = re.search(r'(Card\s*(?:No|Number|#)[:\s]*([0-9Xx\*\s\-]{8,}))', text, flags=re.IGNORECASE)
    if m:
        segment = m.group(1)
        gs = re.findall(r'\d{4}', segment)
        if gs:
            return gs[-1]
    # masked patterns anywhere
    patterns = [
        r'\d{4}[\s\-]*[Xx\*]{2,}\s*[Xx\*]*\s*\d{4}',
        r'\d{6}[\*\sXx]{2,}\d{4}',
        r'[Xx\*]{4,}\s*\d{4}',
        r'\d{4}\s+[Xx\*]{2,}\s+[Xx\*]{2,}\s+(\d{4})'
    ]
    for p in patterns:
        m = re.search(p, text)
        if m:
            gs = re.findall(r'\d{4}', m.group(0))
            if gs:
                return gs[-1]
    # long digit token
    m2 = re.search(r'(\d{12,16})', text)
    if m2:
        return m2.group(1)[-4:]
    # fallback: last 4-digit in top area (avoid year)
    top = text[:5000]
    gs = re.findall(r'\d{4}', top)
    for g in reversed(gs):
        try:
            v = int(g)
            if not (2000 <= v <= 2099):
                return g
        except:
            return g
    return None

def find_statement_period_generic(text):
    # dd/mm/yyyy - dd/mm/yyyy
    m = re.search(r'(\d{1,2}/\d{1,2}/\d{4})\s*(?:to|-|–)\s*(\d{1,2}/\d{1,2}/\d{4})', text)
    if m: return f"{m.group(1)} - {m.group(2)}"
    # MonthName d, yyyy to MonthName d, yyyy
    m2 = re.search(r'([A-Za-z]{3,9})\s+(\d{1,2}),?\s*(\d{4})\s*(?:to|-|–)\s*([A-Za-z]{3,9})\s+(\d{1,2}),?\s*(\d{4})', text)
    if m2:
        mm = {'jan':'01','feb':'02','mar':'03','apr':'04','may':'05','jun':'06','jul':'07','aug':'08','sep':'09','oct':'10','nov':'11','dec':'12'}
        def moncode(s): return mm.get(s[:3].lower())
        m1 = moncode(m2.group(1)); d1=int(m2.group(2)); y1=m2.group(3)
        m3 = moncode(m2.group(4)); d2=int(m2.group(5)); y2=m2.group(6)
        if m1 and m3: return f"{d1:02d}/{m1}/{y1} - {d2:02d}/{m3}/{y2}"
    return None

def find_payment_date_generic(text, lines):
    # dd/mm/yyyy
    m = re.search(r'Payment\s+Due\s+Date[^\n]{0,80}(\d{1,2}/\d{1,2}/\d{4}|Immediate)', text, flags=re.IGNORECASE)
    if m: return m.group(1)
    # month-name style
    m2 = re.search(r'Payment\s+Due\s+Date[^\n]{0,80}([A-Za-z]{3,9}\s+\d{1,2},?\s*\d{4})', text, flags=re.IGNORECASE)
    if m2:
        return _monthday_to_ddmm(m2.group(1))
    # scan lines around 'Payment Due'
    for i, line in enumerate(lines[:300]):
        if re.search(r'Payment\s+Due', line, flags=re.IGNORECASE):
            block = " ".join(lines[i:i+6])
            m3 = re.search(r'(\d{1,2}/\d{1,2}/\d{4})', block)
            if m3: return m3.group(1)
            m4 = re.search(r'([A-Za-z]{3,9}\s+\d{1,2},?\s*\d{4})', block)
            if m4: return _monthday_to_ddmm(m4.group(1))
    return None

def _monthday_to_ddmm(s):
    s = s.strip()
    m = re.search(r'([A-Za-z]{3,9})\s+(\d{1,2}),?\s*(\d{4})', s)
    if not m: return None
    mmmap = {'jan':'01','feb':'02','mar':'03','apr':'04','may':'05','jun':'06','jul':'07','aug':'08','sep':'09','oct':'10','nov':'11','dec':'12'}
    mon = mmmap.get(m.group(1)[:3].lower())
    day = int(m.group(2)); year = m.group(3)
    if not mon: return None
    return f"{day:02d}/{mon}/{year}"

# ---------------------------
# Bank-specific extractors
# ---------------------------

# HDFC (based on earlier corrected code)
def extract_hdfc(text, debug=False):
    lines = [l for l in text.splitlines() if l.strip()]
    cardLast4 = find_last4_masked(text)
    statementDate = None
    # Statement Period or Date
    sd = re.search(r"Statement\s+Period[:\s]*([0-9]{1,2}/[0-9]{1,2}/[0-9]{2,4}\s*-\s*[0-9]{1,2}/[0-9]{1,2}/[0-9]{2,4})", text, flags=re.IGNORECASE)
    if sd:
        statementDate = sd.group(1)
    else:
        sd2 = re.search(r"Statement\s+Date[:\s]*([0-9]{1,2}/[0-9]{1,2}/[0-9]{2,4})", text, flags=re.IGNORECASE)
        if sd2: statementDate = sd2.group(1)
        else: statementDate = find_statement_period_generic(text)
    # credit limit
    creditLimit = None
    m = re.search(r'Credit\s+Limit[^\n\r]{0,100}([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', text, flags=re.IGNORECASE)
    if m: creditLimit = fmt_amount_raw(m.group(1))
    # due and total
    due = None; total = None
    # try HDFC-specific header patterns
    m2 = re.search(r'Payment\s+Due\s+Date[^\n\r]{0,80}([0-9]{1,2}/[0-9]{1,2}/[0-9]{4}|Immediate)', text, flags=re.IGNORECASE)
    if m2:
        due = m2.group(1)
    # total due - look for Total Dues/Total Payment Due
    m3 = re.search(r'Total\s+(?:Dues|Payment\s+Due|Amount\s+Due)[^\d\r\n]{0,40}([0-9,]+\.\d{2})', text, flags=re.IGNORECASE)
    if m3:
        total = fmt_amount_raw(m3.group(1))
    else:
        # fallback: near a date
        m4 = re.search(r'([0-9]{1,2}/[0-9]{1,2}/[0-9]{4}).{0,60}?([0-9,]+\.\d{2})', text, flags=re.DOTALL)
        if m4:
            due = due or m4.group(1)
            total = fmt_amount_raw(m4.group(2))
    return {
        "cardLast4": cardLast4,
        "statementDate": statementDate,
        "creditLimit": creditLimit,
        "totalDue": total,
        "dueDate": due
    }

# AXIS
def extract_axis(text, debug=False):
    lines = [l for l in text.splitlines() if l.strip()]
    cardLast4 = find_last4_masked(text)
    statementDate = find_statement_period_generic(text)
    creditLimit = None
    totalDue = None
    dueDate = None
    # Axis common labels: "PAYMENT SUMMARY" "Total Payment Due" "Credit Limit"
    m_total = re.search(r'Total\s+Payment\s+Due[^\d\r\n]{0,60}([0-9,]+\.\d{2})', text, flags=re.IGNORECASE)
    if m_total: totalDue = fmt_amount_raw(m_total.group(1))
    else:
        m_t2 = re.search(r'Total\s+Amount\s+Due[^\d\r\n]{0,60}([0-9,]+\.\d{2})', text, flags=re.IGNORECASE)
        if m_t2: totalDue = fmt_amount_raw(m_t2.group(1))
    m_cl = re.search(r'Credit\s+Limit[^\d\r\n]{0,80}([0-9,]+\.\d{2})', text, flags=re.IGNORECASE)
    if m_cl: creditLimit = fmt_amount_raw(m_cl.group(1))
    # due date label
    m_dd = re.search(r'Payment\s+Due\s+Date[^\n\r]{0,80}(\d{1,2}/\d{1,2}/\d{4}|[A-Za-z]{3,9}\s+\d{1,2},?\s*\d{4}|Immediate)', text, flags=re.IGNORECASE)
    if m_dd:
        dd = m_dd.group(1)
        if re.search(r'\d/\d/\d', dd): dueDate = dd
        elif re.search(r'[A-Za-z]', dd): dueDate = _monthday_to_ddmm(dd)
        else: dueDate = dd
    return {
        "cardLast4": cardLast4,
        "statementDate": statementDate,
        "creditLimit": creditLimit,
        "totalDue": totalDue,
        "dueDate": dueDate
    }

# IDFC
def extract_idfc(text, debug=False):
    lines = [l for l in text.splitlines() if l.strip()]
    cardLast4 = find_last4_masked(text)
    statementDate = find_statement_period_generic(text)
    # Total amount due label often "Total Amount Due"
    totalDue = None
    m = re.search(r'Total\s+Amount\s+Due[^\d\r\n]{0,60}([0-9,]+\.\d{2})', text, flags=re.IGNORECASE)
    if m: totalDue = fmt_amount_raw(m.group(1))
    else:
        # fallback: look for "Total Amount Due" and number nearby across lines
        m2 = re.search(r'Total\s+Amount\s+Due', text, flags=re.IGNORECASE)
        if m2:
            pos = m2.start()
            nums = re.findall(r'([0-9]{1,3}(?:,[0-9]{3})*\.\d{2})', text[max(0,pos-200):pos+200])
            if nums:
                totalDue = fmt_amount_raw(nums[-1])
    # Credit limit label
    creditLimit = None
    mcl = re.search(r'Credit\s+Limit[^\d\r\n]{0,80}([0-9,]+\.\d{2})', text, flags=re.IGNORECASE)
    if mcl: creditLimit = fmt_amount_raw(mcl.group(1))
    # due date
    dueDate = find_payment_date_generic(text, lines)
    return {
        "cardLast4": cardLast4,
        "statementDate": statementDate,
        "creditLimit": creditLimit,
        "totalDue": totalDue,
        "dueDate": dueDate
    }

# RBL (tuned)
def extract_rbl(text, debug=False):
    lines = [l for l in text.splitlines() if l.strip()]
    cardLast4 = find_last4_masked(text)
    statementDate = find_statement_period_generic(text)
    # Account summary block: find "ACCOUNT SUMMARY" and scan next lines
    account_block = []
    for i, ln in enumerate(lines[:300]):
        if re.search(r'ACCOUNT\s+SUMMARY', ln, flags=re.IGNORECASE):
            account_block = lines[i+1:i+18]
            break
    if not account_block:
        account_block = lines[:40]
    block_str = " ".join(account_block)
    # credit limit: prefer TOTAL CREDIT LIMIT label
    creditLimit = None
    mcl = re.search(r'TOTAL\s+CREDIT\s+LIMIT[^\d\r\n]{0,80}([0-9,]+\.\d{2})', block_str, flags=re.IGNORECASE)
    if mcl: creditLimit = fmt_amount_raw(mcl.group(1))
    else:
        # pick largest numeric from block (excluding tiny numbers)
        nums = re.findall(r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', block_str)
        if nums:
            vals = sorted([(n, float(re.sub(r'[^\d.]','',n))) for n in nums], key=lambda x: x[1], reverse=True)
            for n,v in vals:
                if v >= 1000:
                    creditLimit = fmt_amount_raw(n); break
    # total due: look for TOTAL AMOUNT DUE or Total Amount Due
    totalDue = None
    mtd = re.search(r'TOTAL\s+AMOUNT\s+DUE[^\d\r\n]{0,80}([0-9,]+\.\d{2})', block_str, flags=re.IGNORECASE)
    if mtd: totalDue = fmt_amount_raw(mtd.group(1))
    else:
        # look globally next to label
        mg = re.search(r'Total\s+Amount\s+Due[^\d\r\n]{0,80}([0-9,]+\.\d{2})', text, flags=re.IGNORECASE)
        if mg: totalDue = fmt_amount_raw(mg.group(1))
    dueDate = None
    mdd = re.search(r'Payment\s+Due\s+Date[^\n\r]{0,80}(\d{1,2}/\d{1,2}/\d{4}|Immediate)', text, flags=re.IGNORECASE)
    if mdd: dueDate = mdd.group(1)
    elif re.search(r'\bImmediate\b', text, flags=re.IGNORECASE):
        dueDate = "Immediate"
    return {
        "cardLast4": cardLast4,
        "statementDate": statementDate,
        "creditLimit": creditLimit,
        "totalDue": totalDue,
        "dueDate": dueDate
    }

# ICICI (tuned)
def extract_icici(text, debug=False):
    lines = [l for l in text.splitlines() if l.strip()]
    cardLast4 = find_last4_masked(text)
    statementDate = find_statement_period_generic(text)
    # statement summary block search
    block = []
    for i, ln in enumerate(lines[:400]):
        if re.search(r'STATEMENT\s+SUMMARY', ln, flags=re.IGNORECASE):
            block = lines[i+1:i+14]; break
    if not block:
        block = lines[:40]
    block_join = " ".join(block)
    # totalDue: find "Total Amount due" label or largest currency in block >= 10
    totalDue = None
    m = re.search(r'Total\s+Amount\s+due[^\d\r\n]{0,80}([0-9,]+\.\d{2})', block_join, flags=re.IGNORECASE)
    if m:
        totalDue = fmt_amount_raw(m.group(1))
    else:
        nums = re.findall(r'([0-9]{1,3}(?:,[0-9]{3})*\.\d{2})', block_join)
        if nums:
            vals = sorted([(n, float(re.sub(r'[^\d.]','',n))) for n in nums], key=lambda x: x[1], reverse=True)
            for n,v in vals:
                if v >= 10:
                    totalDue = fmt_amount_raw(n); break
    # creditLimit: look for Credit Limit (Including cash)
    creditLimit = None
    mcl = re.search(r'Credit\s+Limit[^\d\r\n]{0,80}([0-9,]+\.\d{2})', block_join, flags=re.IGNORECASE)
    if mcl: creditLimit = fmt_amount_raw(mcl.group(1))
    else:
        m2 = re.search(r'([0-9]{1,3}(?:,[0-9]{3})*\.\d{2})', block_join)
        if m2: creditLimit = fmt_amount_raw(m2.group(1))
    # due date: MonthName style in ICICI sample -> normalize
    dueDate = None
    mdd = re.search(r'Payment\s+Due\s+Date[^\n\r]{0,80}([A-Za-z]{3,9}\s+\d{1,2},?\s*\d{4}|\d{1,2}/\d{1,2}/\d{4}|Immediate)', text, flags=re.IGNORECASE)
    if mdd:
        token = mdd.group(1)
        if re.search(r'\d/\d/\d', token): dueDate = token
        elif re.search(r'[A-Za-z]', token): dueDate = _monthday_to_ddmm(token)
        else: dueDate = token
    return {
        "cardLast4": cardLast4,
        "statementDate": statementDate,
        "creditLimit": creditLimit,
        "totalDue": totalDue,
        "dueDate": dueDate
    }

# ---------------------------
# Autodetect
# ---------------------------
def detect_bank(text):
    txt = text.lower()
    scores = {}
    keywords = {
        "hdfc": ["hdfc", "hdfc bank", "hdfc bank credit"],
        "axis": ["axis bank", "axis", "total payment due", "payment summary"],
        "idfc": ["idfc", "idfc bank"],
        "rbl": ["rbl bank", "moneytap", "account summary", "total amount due"], 
        "icici": ["icici", "i-mobile", "imobile", "statement summary", "credit summary"]
    }
    for bank, kw in keywords.items():
        scores[bank] = sum(txt.count(k) for k in kw)
    # choose max score if >0 else None
    bank = max(scores.items(), key=lambda x: x[1])
    return bank[0] if bank[1] > 0 else None

# ---------------------------
# Main CLI
# ---------------------------
PARSERS = {
    "hdfc": extract_hdfc,
    "axis": extract_axis,
    "idfc": extract_idfc,
    "rbl": extract_rbl,
    "icici": extract_icici
}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", help="path to PDF statement")
    ap.add_argument("--bank", choices=list(PARSERS.keys()), help="bank to use (overrides autodetect)")
    ap.add_argument("--debug", action="store_true", help="show debug preview")
    args = ap.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        print("File not found:", pdf_path); sys.exit(1)

    text = load_text(pdf_path)
    if args.debug:
        print("---- RAW PREVIEW (first 2000 chars) ----")
        print(text[:2000])
        print("---- END PREVIEW ----\n")

    bank = args.bank or detect_bank(text)
    if not bank:
        # fallback: default HDFC if unknown
        bank = "hdfc"
        if args.debug:
            print("[debug] bank autodetect failed; defaulting to hdfc")

    if args.debug:
        print(f"[debug] Using bank parser -> {bank}")

    result = PARSERS[bank](text, debug=args.debug)

    # Ensure keys exist and are strings or null
    final = {
        "cardLast4": result.get("cardLast4"),
        "statementDate": result.get("statementDate"),
        "creditLimit": result.get("creditLimit"),
        "totalDue": result.get("totalDue"),
        "dueDate": result.get("dueDate")
    }

    print(json.dumps(final, indent=2))
    outname = f"{pdf_path.stem}.{bank}.parsed.json"
    outpath = pdf_path.with_name(outname)
    outpath.write_text(json.dumps(final, indent=2), encoding="utf-8")
    if args.debug:
        print(f"[debug] Saved -> {outpath}")
    else:
        print("Saved parsed JSON ->", outpath)

if __name__ == "__main__":
    import argparse
    main()
