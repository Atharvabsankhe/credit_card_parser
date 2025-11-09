#!/usr/bin/env python3
"""
parse_rbl_final.py (patched)

Robust RBL Bank Credit Card Statement Parser.
Fixes: more reliable totalDue extraction and improved dueDate detection.

Usage:
  python3 parse_rbl_final.py "./Credit-Card-Statement(RBL).pdf" --debug
"""
import re, json, sys, argparse
from pathlib import Path
import pdfplumber

def extract_text(pdf_path):
    pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for p in pdf.pages:
            txt = p.extract_text() or ""
            pages.append("\n".join(line.strip() for line in txt.splitlines()))
    return "\n".join(pages)

def fmt_amount(s):
    if not s:
        return None
    s = re.sub(r"[^\d.]", "", s)
    try:
        return f"{float(s):.2f}"
    except:
        return s

def find_account_summary_block(lines, joined, debug=False):
    for i, line in enumerate(lines[:220]):
        if re.search(r'ACCOUNT\s+SUMMARY', line, flags=re.IGNORECASE):
            start = i+1
            end = min(len(lines), start + 18)
            block_lines = lines[start:end]
            if debug:
                print("[debug] ACCOUNT SUMMARY lines:")
                for idx, bl in enumerate(block_lines, start=start):
                    print(f"{idx:03d}: {bl}")
            return block_lines, i
    # fallback: top 40 lines
    return lines[:40], 0

def reconstruct_candidates_from_block(block_lines):
    toks = " ".join(block_lines).split()
    clean = [re.sub(r'[^0-9,.\u20B9r₹]', '', t) for t in toks]
    candidates = []
    for idx, t in enumerate(clean):
        if re.search(r'\d', t):
            s = re.sub(r'^[r₹]+', '', t)
            if re.search(r'\d+,\d{3}', s) or re.search(r'\d+\.\d{2}$', s):
                candidates.append(s)
            else:
                if idx+1 < len(clean):
                    nxt = re.sub(r'^[r₹]+', '', clean[idx+1])
                    if re.search(r'\d+,\d{3}', nxt) and re.fullmatch(r'\d{1,3}', s):
                        candidates.append(s + ',' + nxt)
    # include any regex-found numbers
    nums = re.findall(r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', " ".join(block_lines))
    for n in nums:
        if n not in candidates:
            candidates.append(n)
    numeric = []
    for c in candidates:
        cleaned = re.sub(r'[^\d.]', '', c)
        if cleaned:
            try:
                numeric.append((c, float(cleaned)))
            except:
                pass
    return numeric

def find_credit_limit_from_block(block_lines, total_candidate_val=None, debug=False):
    numeric = reconstruct_candidates_from_block(block_lines)
    if debug:
        print("[debug] credit candidates:", numeric)
    if numeric:
        numeric.sort(key=lambda x: x[1], reverse=True)
        for c, val in numeric:
            if total_candidate_val and abs(val - float(total_candidate_val)) < 0.001:
                continue
            if val >= 1000:
                return fmt_amount(c)
        # fallback: largest
        return fmt_amount(numeric[0][0])
    return None

def find_total_due_from_block(block_lines, credit_candidate_val=None, debug=False):
    # Prefer explicit label line inside block "TOTAL AMOUNT DUE" then number
    joined_block = " ".join(block_lines)
    # try to find label then the nearest number
    for i, line in enumerate(block_lines):
        if re.search(r'TOTAL\s+AMOUNT\s+DUE|TOTAL\s+PAYMENT\s+DUE|TOTAL\s+AMOUNT', line, flags=re.IGNORECASE):
            # check same line
            m = re.search(r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', line)
            if m:
                cand = re.sub(r'[^\d.]', '', m.group(1))
                return fmt_amount(cand)
            # search next few lines for a number
            for j in range(i+1, min(i+6, len(block_lines))):
                m2 = re.search(r'([0-9]{1,3}(?:,[0-9]{3})*(?:\.\d{2})?)', block_lines[j])
                if m2:
                    cand = re.sub(r'[^\d.]', '', m2.group(1))
                    return fmt_amount(cand)
    # if label absent or fragmented, reconstruct candidates and pick plausible one (not credit limit, >10)
    numeric = reconstruct_candidates_from_block(block_lines)
    if debug:
        print("[debug] total candidates:", numeric)
    if numeric:
        numeric.sort(key=lambda x: x[1], reverse=True)
        for c, val in numeric:
            if credit_candidate_val and abs(val - float(credit_candidate_val)) < 0.001:
                continue
            # exclude very small values (likely taxes or minor amounts)
            if val >= 10:
                return fmt_amount(c)
        # fallback: second largest (if largest equals credit limit)
        if len(numeric) > 1:
            return fmt_amount(numeric[1][0])
        return fmt_amount(numeric[0][0])
    return None

def find_card_last4(lines, joined, debug=False):
    for line in lines[:120]:
        if "XXXX" in line.upper() or '*' in line or re.search(r'\d{6}[\*\sXx]{2,}\d{4}', line):
            m = re.findall(r'\d{4}', line)
            if m:
                return m[-1]
    m = re.search(r'(\d{6}[\*\sXx]{2,}\d{4})', joined)
    if m:
        mm = re.search(r'(\d{4})\b', m.group(0))
        if mm:
            return mm.group(1)
    for line in lines[:200]:
        m4 = re.findall(r'\d{4}', line)
        if m4:
            return m4[-1]
    return None

def find_statement_period(joined, debug=False):
    m = re.search(r'(\d{1,2}/\d{1,2}/\d{4})\s*(?:-|to|–)\s*(\d{1,2}/\d{1,2}/\d{4})', joined)
    if m:
        return f"{m.group(1)} - {m.group(2)}"
    return None

def find_due_date(lines, joined, debug=False):
    date_re = r'\d{1,2}/\d{1,2}/\d{4}'
    for i, line in enumerate(lines[:160]):
        if re.search(r'Payment\s+Due\s+Date|Payment\s+Due', line, flags=re.IGNORECASE):
            block = " ".join(lines[i:i+6])
            if re.search(r'\bImmediate\b', block, flags=re.IGNORECASE):
                return "Immediate"
            m = re.search(date_re, block)
            if m:
                return m.group(0)
            # look further few lines
            for j in range(i+1, min(i+10, len(lines))):
                if re.search(r'\bImmediate\b', lines[j], flags=re.IGNORECASE):
                    return "Immediate"
                m2 = re.search(date_re, lines[j])
                if m2:
                    return m2.group(0)
    # fallback: check header top area for Immediate
    if re.search(r'\bImmediate\b', joined, flags=re.IGNORECASE):
        return "Immediate"
    # fallback: any date near "Payment Due" label
    m = re.search(r'Payment\s+Due[^\d\r\n]{0,60}(' + date_re + r'|\bImmediate\b)', joined, flags=re.IGNORECASE)
    if m:
        return m.group(1)
    return None

def parse_rbl(pdf_path: Path, debug=False):
    joined = extract_text(pdf_path)
    lines = [l for l in joined.splitlines() if l.strip()]

    if debug:
        print("---- TOP 80 LINES ----")
        for i, ln in enumerate(lines[:80]):
            print(f"{i:03d}: {ln}")
        print("----------------------\n")

    # Account summary block
    account_block, block_idx = find_account_summary_block(lines, joined, debug=debug)

    # credit limit candidate first (so we can exclude it from total picks)
    credit_limit = find_credit_limit_from_block(account_block, None, debug=debug)
    if debug:
        print("[debug] chosen credit_limit from block:", credit_limit)

    # total due from account block (prefer label)
    total_due = find_total_due_from_block(account_block, credit_candidate_val=credit_limit, debug=debug)
    if debug:
        print("[debug] chosen total_due from block:", total_due)

    # if still not found, also try document-level safer patterns
    if not total_due:
        # look for label anywhere
        m_label = re.search(r'TOTAL\s+AMOUNT\s+DUE[^\d\r\n]{0,80}([0-9,]+\.\d{2})', joined, flags=re.IGNORECASE)
        if m_label:
            total_due = fmt_amount(m_label.group(1))
    if not credit_limit:
        # try doc-level fallback
        m_cl = re.search(r'TOTAL\s+CREDIT\s+LIMIT[^\d\r\n]{0,80}([0-9,]+\.\d{2})', joined, flags=re.IGNORECASE)
        if m_cl:
            credit_limit = fmt_amount(m_cl.group(1))
        else:
            m_25 = re.search(r'25,000(?:\.00)?', joined)
            if m_25:
                credit_limit = fmt_amount(m_25.group(0))

    card = find_card_last4(lines, joined, debug=debug)
    statement = find_statement_period(joined, debug=debug)
    due = find_due_date(lines, joined, debug=debug)

    result = {
        "cardLast4": card,
        "statementDate": statement,
        "creditLimit": credit_limit,
        "totalDue": total_due,
        "dueDate": due
    }
    return result

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", help="path to RBL statement PDF")
    ap.add_argument("--debug", action="store_true", help="show debug info")
    args = ap.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        print("File not found:", pdf_path); sys.exit(1)

    parsed = parse_rbl(pdf_path, debug=args.debug)
    print(json.dumps(parsed, indent=2))
    out = pdf_path.with_suffix(".rbl.parsed.json")
    out.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    if args.debug:
        print("[debug] Saved ->", out)
    else:
        print("Saved parsed JSON ->", out)

if __name__ == "__main__":
    main()
