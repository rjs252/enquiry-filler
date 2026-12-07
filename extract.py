"""Offline reader for the front page of a Scope of Work PDF. Nothing leaves the PC."""
import re
from datetime import date, datetime, timedelta

import pdfplumber

# Each field -> wording variants (matched loosely, after normalising).
LABELS = {
    "title":    ["project title", "title"],
    "site_name": ["site name"],
    "address":  ["site address", "address"],
    "postcode": ["postcode", "post code"],
    "tender_date": ["tender response date", "response date", "tender return date"],
    "contact":  ["project contact", "contact"],
    "email":    ["email address", "email", "e-mail"],
    "phone":    ["phone number", "phone", "telephone", "tel"],
    "fw_a":     ["tender against framework", "framework", "framework number", "framework reference"],
    "fw_b":     ["fa number", "fa no", "fa ref", "fa reference"],
}
# Labels that exist on the sheet but are not ours; they stop multi-line values.
OTHER_LABELS = ["risk number", "what3words of site entrance", "what3words of project",
                "what3words", "tender issue date", "tender clarification date",
                "tender against framework", "fa number", "clarification date"]

PLACEHOLDERS = ("click or tap", "n/a", "tbc", "tbd", "enter a date", "dd/mm")


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def clean(s):
    return re.sub(r"[ \t]+", " ", (s or "").replace("\r", "")).strip()


def is_placeholder(v):
    n = (v or "").strip().lower()
    return (not n) or any(p in n for p in PLACEHOLDERS)


def _match_field(label):
    n = norm(label)
    if not n:
        return None
    for key, variants in LABELS.items():
        for v in variants:
            if n == v:
                return key
    for key, variants in LABELS.items():          # looser: label contains variant
        for v in variants:
            if len(v) > 5 and v in n and not any(o in n for o in OTHER_LABELS):
                return key
    return None


def _from_tables(page):
    found = {}
    for settings in (None, {"vertical_strategy": "text", "horizontal_strategy": "lines"}):
        try:
            tables = page.extract_tables(settings) if settings else page.extract_tables()
        except Exception:
            tables = []
        for t in tables:
            for row in t:
                cells = [clean(c) for c in row if c is not None]
                if len(cells) < 2:
                    continue
                key = _match_field(cells[0])
                if key and key not in found:
                    val = clean(" ".join(c for c in cells[1:] if c))
                    # keep line breaks for multi-line text (title) from the raw cell
                    raw = next((c for c in row[1:] if c), "")
                    found[key] = clean(raw.replace("\n", " ")) or val
        if found:
            break
    return found


def _from_text(page):
    """Fallback when no table lines exist: 'Label  value' lines, wrapped lines appended."""
    text = page.extract_text() or ""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    found, current = {}, None
    all_other = sorted(OTHER_LABELS, key=len, reverse=True)
    for line in lines:
        n = norm(line)
        hit = None
        for key, variants in LABELS.items():
            for v in sorted(variants, key=len, reverse=True):
                if n == v or n.startswith(v + " "):
                    hit = (key, line[len(v):].lstrip(" :-\t")) if line.lower().startswith(v) else None
                    if hit:
                        break
            if hit:
                break
        if hit and hit[0] not in found:
            current = hit[0]
            found[current] = hit[1]
        elif any(n.startswith(o) for o in all_other):
            current = None
        elif current:
            found[current] = (found[current] + " " + line).strip()
    return found


def parse_date(s):
    s = clean(s)
    if is_placeholder(s):
        return None
    m = re.search(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})", s)
    if m:
        d, mo, y = int(m[1]), int(m[2]), int(m[3])
        if y < 100:
            y += 2000
        try:
            return date(y, mo, d)
        except ValueError:
            pass
    for fmt in ("%d %B %Y", "%d %b %Y", "%d %B %y", "%d %b %y"):
        mm = re.search(r"\d{1,2} [A-Za-z]{3,9} \d{2,4}", s)
        if mm:
            try:
                return datetime.strptime(mm[0], fmt).date()
            except ValueError:
                pass
    return None


def this_friday(today):
    # days until Friday: Fri 0, Thu 1, Wed 2, Tue 3, Mon 4, Sun 5, Sat 6 (matches the old flow)
    return today + timedelta(days=(4 - today.weekday()) % 7)


def tender_text(raw, today=None):
    """Return (text for the form, note)."""
    today = today or date.today()
    d = parse_date(raw)
    if d is None or d < today:
        d = this_friday(today) + timedelta(days=28)
        return d.strftime("%Y/%m/%d") + " 17:00", "No usable tender date - defaulted"
    return d.strftime("%d/%m/%Y") + " 17:00", ""   # as the old flow did


def address_lines(address, postcode):
    """Split 'Tow Path, Shepperton' into lines for Address Line 1-7 (postcode has its own box)."""
    parts = [clean(p) for p in re.split(r"[,\n]+", address or "")]
    pc = norm(postcode)
    return [p for p in parts if p and norm(p) != pc][:7]


# Region from the postcode (offline - nothing is looked up online).
# Rule: inside the M25 (London side) = South East; east of it (Kent, Essex...) = South East;
# everything else outside it = Thames Valley. Whole postcode areas are sorted below; areas the M25
# cuts through are sorted district by district (approximate - the doubtful ones are flagged).
SE_AREAS = {"E", "EC", "N", "NW", "SE", "SW", "W", "WC", "BR", "CR", "SM", "HA", "IG", "RM", "DA",
            "ME", "CT", "TN", "SS", "CM", "CO", "IP", "NR", "CB", "PE"}
# area -> (districts inside/east => South East, districts outside => Thames Valley, flagged districts)
SPLIT = {
    "EN": ({1, 2, 3, 4, 5, 8, 9}, {6, 7, 10, 11}, {6, 7, 8, 9, 10, 11}),
    "KT": (set(range(1, 22)), {22, 23, 24}, {16, 22}),
    "TW": (set(range(1, 20)), {20}, {19, 20}),
    "UB": ({1, 2, 3, 4, 5, 6, 7, 8, 10, 11}, {9}, {9}),
    "WD": ({1, 2, 6, 7, 17, 18, 19, 23, 24, 25}, {3, 4, 5}, {7}),
}
FLAG_TV_AREAS = {"RH", "BN", "SG"}          # outside the M25 but close to it


def region_for(postcode):
    m = re.match(r"\s*([A-Za-z]{1,2})(\d{1,2})", postcode or "")
    if not m:
        return "Thames Valley", "No postcode found - Region left as Thames Valley, please check it."
    area, num = m.group(1).upper(), int(m.group(2))
    district = f"{area}{num}"
    if area in SPLIT:
        inside, outside, flagged = SPLIT[area]
        if num in inside:
            region = "South East"
        elif num in outside:
            region = "Thames Valley"
        else:
            return "Thames Valley", f"Postcode {district} not in the region table - Region set to Thames Valley, please check."
        note = (f"Region set to {region} from postcode {district} (right next to the M25) - please check."
                if num in flagged else "")
        return region, note
    if area in SE_AREAS:
        return "South East", ""
    if area in FLAG_TV_AREAS:
        return "Thames Valley", f"Region set to Thames Valley from postcode {district} (close to the M25) - please check."
    return "Thames Valley", ""


FA_RE = re.compile(r"\bFA\s*[-.:]?\s*(\d{3,5})\b", re.I)


def find_framework_no(data, page_text):
    """Framework number like FA1469: from the framework rows first, else anywhere on page 1."""
    for key in ("fw_a", "fw_b"):
        m = FA_RE.search(data.get(key, "") or "")
        if m:
            return "FA" + m.group(1)
    m = FA_RE.search(page_text or "")
    return "FA" + m.group(1) if m else ""


def read_scope(path, today=None):
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[0]
        data = _from_tables(page)
        text_data = _from_text(page)
        page_text = page.extract_text() or ""
        for k, v in text_data.items():      # fill gaps the table reader missed
            data.setdefault(k, v)
    data = {k: clean(v) for k, v in data.items()}
    data["framework_no"] = find_framework_no(data, page_text)
    for k in ("email",):
        m = re.search(r"[\w.+\-']+@[\w\-]+(?:\.[\w\-]+)+", data.get(k, ""))
        data[k] = m.group(0) if m else data.get(k, "")
    if data.get("phone"):
        data["phone"] = re.sub(r"[^\d+ ()]", "", data["phone"]).strip()
    if data.get("postcode"):
        data["postcode"] = data["postcode"].upper()

    contact = data.get("contact", "")
    if norm(contact) == "terence anderson":
        contact = "Terry Anderson"
    parts = contact.split(" ", 1)
    data["forename"] = parts[0] if parts and parts[0] else ""
    data["surname"] = parts[1].strip() if len(parts) > 1 else ""
    data["contact"] = contact

    data["address_lines"] = address_lines(data.get("address", ""), data.get("postcode", ""))
    data["tender_text"], data["tender_note"] = tender_text(data.get("tender_date", ""), today)
    td = parse_date(data.get("tender_date", ""))
    t0 = today or date.today()
    data["tender_date_obj"] = td if (td and td >= t0) else this_friday(t0) + timedelta(days=28)
    data["framework"] = "TWUL - M&E - GMES - FA1357"      # default when the sheet gives none/unknown
    data["customer"] = "THAMES WATER"
    data["region"], data["region_note"] = region_for(data.get("postcode", ""))
    data["missing"] = [k for k in ("title", "site_name", "contact", "email", "phone")
                       if not data.get(k)]
    return data


if __name__ == "__main__":
    import json, sys
    for p in sys.argv[1:]:
        print(p)
        print(json.dumps(read_scope(p), indent=2, ensure_ascii=False))
