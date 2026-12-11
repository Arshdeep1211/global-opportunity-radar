"""Human reviewed shortlist export."""
import csv
import io

COLUMNS = ("title", "company", "opportunity_type", "work_type", "country", "location",
           "posted_at", "deadline", "rate", "application_cost", "remote_eligibility",
           "score", "source", "canonical_url", "source_evidence_url", "review_state",
           "verification_state", "verified_at")


def safe_cell(value):
    text = "" if value is None else str(value)
    # Spreadsheet programs may interpret formulas after trimming leading whitespace.
    if text.startswith(("\t", "\0")) or text.lstrip(" \t\r\n\0").startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def shortlist_csv(records, screening_reason):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(COLUMNS)
    for item in records:
        if item.get("review_state") not in {"saved", "proposed"} or screening_reason(item):
            continue
        writer.writerow([safe_cell((item.get("verification") or {}).get("verified_at") if column == "verified_at"
            else item.get(column)) for column in COLUMNS])
    return output.getvalue().encode("utf-8-sig")
