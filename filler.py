"""Opens the New Enquiry page in Chrome and fills it in. NEVER presses Save."""
import difflib
import os
import re
import queue
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = "https://www.bridgesltd.online/EnquiryManager/NewEnquiry"
PROFILE = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "EnquiryFiller" / "chrome-profile"
FLAG_CSS = "outline:3px solid #e67e00 !important;background:#fff4e0 !important;"


def _flag(page, selector):
    """Highlight a field the reviewer must fill in themselves."""
    try:
        page.evaluate("""([s,css]) => { const e=document.querySelector(s);
            if(e){ e.style.cssText += ';'+css; } }""", [selector, FLAG_CSS])
    except Exception:
        pass


def _wait_option(page, select_sel, text=None, timeout=8000):
    js = """([s,t]) => { const e=document.querySelector(s); if(!e) return false;
        const o=[...e.options].filter(x=>x.value!=='');
        return t ? o.some(x=>x.text.trim().toUpperCase()===t.toUpperCase()) : o.length>0; }"""
    try:
        page.wait_for_function(js, arg=[select_sel, text], timeout=timeout)
        return True
    except Exception:
        return False


def _key(s):
    return re.sub(r"[^A-Z0-9]+", "", (s or "").upper())


GENERIC = {"sps", "stw", "wwtw", "wtw", "stat", "station", "sewage", "pumping", "works", "treatment",
           "mcc", "ps", "site", "water", "plant", "the", "and", "awtw", "wbs", "booster", "advanced"}


def _tok(s):
    return {w for w in _tokens(s) if w not in GENERIC}


def _name_part(text):
    """The site name is the part of a dropdown entry before the first comma (the rest is its address)."""
    return text.split(",")[0].strip()


def _tok_match(a, b):
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def _best_site(name, opts):
    """Pick the dropdown entry for a site name, forgiving typos but NOT guessing between different
    sites. Compares only the name part of each entry. Returns (value, was_fuzzy)."""
    k = _key(name)
    if not k:
        return None, False
    keyed = [(v, t, _key(_name_part(t))) for v, t in opts]
    for test in (lambda o: o == k, lambda o: o.startswith(k) and len(o) <= len(k) + 40,
                 lambda o: len(k) > 5 and k in o):
        for v, t, o in keyed:
            if test(o):
                return v, False
    want = _tok(name)
    best = (0.0, None)
    for v, t, o in keyed:
        have = _tok(_name_part(t))
        if want and have and all(any(_tok_match(w, h) for h in have) for w in want):
            s = 1.0 - 0.01 * abs(len(have) - len(want))      # fewer extra words = better
        else:
            s = difflib.SequenceMatcher(None, k, o).ratio()
            s = s if s >= 0.88 else 0.0
        if s > best[0]:
            best = (s, v)
    return (best[1], True) if best[0] > 0 else (None, False)


def _select_flex(page, sel, label, contains):
    """Select by exact label, else by an entry containing a key phrase (ignoring case)."""
    try:
        page.select_option(sel, label=label, timeout=3000)
        return
    except Exception:
        pass
    val = page.evaluate("""([sel, c]) => { const e = document.querySelector(sel);
        const o = [...e.options].find(x => x.text.toUpperCase().includes(c.toUpperCase()));
        return o ? o.value : null; }""", [sel, contains])
    if val is None:
        raise ValueError(f"no '{label}' option")
    page.select_option(sel, value=val)


def _close_picker(page):
    """Close the date/time picker popup (it otherwise stays open over the form)."""
    try:
        page.evaluate("""() => {
            const e = document.querySelector('#TenderReturnDate');
            try { if (window.jQuery && window.jQuery.fn.datetimepicker) window.jQuery(e).datetimepicker('hide'); } catch (x) {}
            try { if (window.jQuery && window.jQuery.fn.datepicker) window.jQuery(e).datepicker('hide'); } catch (x) {}
            if (e) e.blur();
            document.querySelectorAll('.xdsoft_datetimepicker, .datepicker, .bootstrap-datetimepicker-widget, .flatpickr-calendar')
                .forEach(x => { x.style.display = 'none'; x.classList.remove('open'); });
        }""")
    except Exception:
        pass


ACRONYMS = [("AWTW", "ADVANCED WATER TREATMENT WORKS"), ("WTW", "WATER TREATMENT WORKS"),
            ("WBS", "WATER BOOSTER STATION"), ("SPS", "SEWAGE PUMPING STATION"),
            ("STW", "SEWAGE TREATMENT WORKS")]


def _fmt(s):
    """Capitals, and no full stop at the end of a word."""
    s = re.sub(r"(?<=[A-Za-z0-9])\.+(?=\s|$|,|\))", "", s or "")
    return s.upper().strip()


def _fmt_site(s):
    """For new sites/addresses: also spell out the usual acronyms (SPS, WTW, ...)."""
    s = _fmt(s)
    for short, full in ACRONYMS:
        s = re.sub(rf"\b{short}\b", full, s)
    return s


def _expand_tokens(s):
    s = (s or "").upper()
    for short, full in ACRONYMS:
        s = re.sub(rf"\b{short}\b", full, s)
    return _tokens(s)


def _strip_site(title, site):
    """Remove the site name from the project title (ignoring punctuation/spacing differences)."""
    if not site or not _key(site):
        return title, False
    out = None
    pat = r"[\W_]*".join(re.escape(c) for c in _key(site))
    m = re.search(pat, title, re.I)
    if m:
        out = title[:m.start()] + " " + title[m.end():]
    else:
        # The title may name the site differently (e.g. "Manor Road WTW" vs "Manor Road Water
        # Treatment Works, Wantage"): test the first/last section split at " - ", " – " or ": ".
        parts = re.split(r"(\s+[\u2013\u2014-]\s+|:\s+)", title)
        want = _expand_tokens(site)
        if len(parts) >= 3 and want:
            for idx in (0, len(parts) - 1):
                have = _expand_tokens(parts[idx])
                if not have or not (have - GENERIC):
                    continue
                hit_a = sum(any(_tok_match(h, w) for w in want) for h in have) / len(have)
                hit_b = sum(any(_tok_match(w, h) for h in have) for w in want) / len(want)
                if hit_a >= 0.8 or hit_b >= 0.8:
                    rest = parts[1:] if idx == 0 else parts[:-1]
                    out = "".join(rest)
                    break
    if out is None:
        return title, False
    out = re.sub(r"\s+", " ", out).strip(" \t-\u2013\u2014:|,;/")
    out = re.sub(r"^(?:at|for|on|in|to|the)\b\s*|\s*\b(?:at|for|on|in|to|the)$", "", out, flags=re.I).strip(" -\u2013\u2014:|,;/")
    if len(_key(out)) < 3:
        return title, False
    return out, True


def _tokens(s):
    t = [re.sub(r"s$", "", w) for w in re.findall(r"[a-z0-9]+", (s or "").lower())]
    return {w for w in t if len(w) > 2}


def _best_contact(name, opts):
    """Exact name (ignoring case/spacing), else a very close one. Returns (value, was_fuzzy)."""
    k = _key(name)
    if not k:
        return None, False
    for v, t in opts:
        if _key(t) == k:
            return v, False
    best = max(((difflib.SequenceMatcher(None, k, _key(t)).ratio(), v) for v, t in opts),
               default=(0, None))
    return (best[1], True) if best[0] >= 0.88 else (None, False)


def _add_site(page, d, notes):
    """Open the site 'Add' form and fill it from the sheet. Does NOT save."""
    opened = False
    for sel in ("#addsitelink", "#addsiteaddresslink", "#addsiteslink"):
        if page.locator(sel).count():
            page.click(sel)
            opened = True
            break
    if not opened:       # the 'Add' link that follows the Site dropdown in the page
        opened = page.evaluate("""() => { const s=document.querySelector('#FKSiteAddressID');
            if(!s) return false;
            const all=[...document.querySelectorAll('a')];
            const a=all.find(x => (s.compareDocumentPosition(x) & Node.DOCUMENT_POSITION_FOLLOWING)
                  && /^\\s*\\+?\\s*add\\s*$/i.test(x.textContent));
            if(!a) return false; a.click(); return true; }""")
    if not opened:
        raise RuntimeError("no add-site link")
    specs = [["sitename", ["sitename", "SiteName"], "Site Name:"]]
    specs += [[f"AddressLine{i}", [f"AddressLine{i}", f"Address Line{i}"], f"Address Line{i}:"] for i in range(1, 8)]
    specs += [["PostCode", ["PostCode", "Postcode"], "Post Code:"]]
    find_js = """(specs) => {
        const res = {};
        const inputs = [...document.querySelectorAll('input,textarea')]
            .filter(e => e.type !== 'hidden' && e.offsetParent !== null);
        const norm = s => s.replace(/\\s+/g, '').toLowerCase();
        for (const [key, ids, label] of specs) {
            let el = null;
            for (const id of ids) {
                el = inputs.find(i => i.id.toLowerCase() === id.toLowerCase());
                if (el) break;
            }
            if (!el && label) {
                const lab = [...document.querySelectorAll('label,td,th,span,div,b,strong,p')]
                    .find(x => x.children.length < 2 && norm(x.textContent) === norm(label));
                if (lab) el = inputs.find(i => lab.compareDocumentPosition(i) & Node.DOCUMENT_POSITION_FOLLOWING);
            }
            if (el) { el.setAttribute('data-ef', key); res[key] = true; } else res[key] = false;
        }
        res._ids = inputs.map(i => i.id).filter(Boolean).slice(0, 30);
        return res; }"""
    found = {}
    for _ in range(8):                      # the form may slide open; look for up to ~8 seconds
        page.wait_for_timeout(1000)
        found = page.evaluate(find_js, specs)
        if found.get("sitename"):
            break
    if not found.get("sitename"):
        raise RuntimeError("add-site form fields not found; fields on page: " + ", ".join(found.get("_ids", [])))

    def put(key, value):
        if found.get(key) and value is not None:
            page.fill(f'[data-ef="{key}"]', value, force=True, timeout=4000)

    def fill_all():
        put("sitename", _fmt_site(d.get("site_name", "")))
        for i, line in enumerate(d.get("address_lines", [])[:7], start=1):
            put(f"AddressLine{i}", _fmt_site(line))
        put("PostCode", _fmt(d.get("postcode", "")))
    fill_all()
    page.wait_for_timeout(500)
    if not page.input_value('[data-ef="sitename"]'):       # something cleared it - once more
        fill_all()
    notes.append("Site is new - 'Add site' form filled in, please check and save it.")


def fill_enquiry(context, d):
    """Fill one tab. Returns a list of notes (things the reviewer should check)."""
    notes = []
    page = context.new_page()
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector("#FKCustomerCompanyID", timeout=30000)

    def step(name, fn, flag=None):
        try:
            fn()
        except Exception as e:
            notes.append(f"{name}: could not be filled ({type(e).__name__})")
            if flag:
                _flag(page, flag)

    # Customer
    step("Customer", lambda: page.select_option("#FKCustomerCompanyID", label=d["customer"]),
         "#FKCustomerCompanyID")
    page.wait_for_timeout(1000)

    # Contact
    def contact():
        name = d.get("contact", "")
        if not name:
            raise ValueError("no contact on sheet")
        _wait_option(page, "#FKCustomerContactID")
        opts = page.eval_on_selector_all(
            "#FKCustomerContactID option", "o=>o.map(x=>[x.value,x.text.trim()])")
        match, fuzzy = _best_contact(name, [(v, t) for v, t in opts if v])
        if match:
            page.select_option("#FKCustomerContactID", value=match)
            if fuzzy:
                notes.append("Contact: closest match chosen (spelling differs from the sheet) - please check it.")
        else:
            page.click("#addcontactlink")
            page.wait_for_selector("#Forename", state="visible", timeout=8000)
            page.fill("#Forename", _fmt(d["forename"]))
            page.fill("#Surname", _fmt(d["surname"]))
            page.fill("#MobileNumber", re.sub(r"\D", "", d.get("phone", "")))
            page.fill("#EmailAddress", d.get("email", "").upper())
            notes.append("Contact is new - 'Add contact' form filled in, please check and save it.")
    step("Contact", contact, "#FKCustomerContactID")

    def framework():
        want = d.get("framework_no", "")
        opts = page.eval_on_selector_all(
            "#FKCompanyFrameworkID option", "o=>o.map(x=>[x.value,x.text.trim()])")
        thames = [(v, t) for v, t in opts if v and re.match(r"\s*(thames\s+water|twul)\b", t, re.I)]
        pick = None
        if want:
            pick = next(((v, t) for v, t in thames if _key(want) in _key(t)), None)
            if pick is None:
                notes.append(f"Framework: {want} on the sheet is not one we recognise - "
                             "used the default, please check.")
        else:
            notes.append("Framework: no framework number on the sheet - used the default.")
        if pick:
            page.select_option("#FKCompanyFrameworkID", value=pick[0])
        else:
            _select_flex(page, "#FKCompanyFrameworkID", d["framework"], "FA1357")
    step("Framework", framework, "#FKCompanyFrameworkID")
    step("Region", lambda: _select_flex(page, "#FKAreaLookUpID", d["region"], d["region"]), "#FKAreaLookUpID")
    if d.get("region_note"):
        notes.append(d["region_note"])

    if d.get("title"):
        desc, removed = _strip_site(d["title"], d.get("site_name", ""))
        if removed:
            notes.append("Site name removed from the description.")
        desc = _fmt(desc)
        step("Description", lambda: page.fill("#ContractDescription", desc), "#ContractDescription")
    else:
        notes.append("Project title not found on sheet - Description left blank.")
        _flag(page, "#ContractDescription")

    def tender():
        d_obj = d["tender_date_obj"]
        # Use the same pattern the page itself shows (it pre-fills today's date and time).
        cur = page.input_value("#TenderReturnDate").strip()
        if re.match(r"^\d{1,2}/\d{1,2}/\d{2,4}", cur):
            want = d_obj.strftime("%d/%m/%Y") + " 17:00"
        else:
            want = d_obj.strftime("%Y/%m/%d") + " 17:00"
        js = """([sel, v]) => { const e = document.querySelector(sel);
            e.focus(); e.value = v;
            e.dispatchEvent(new Event('input', {bubbles: true}));
            e.dispatchEvent(new Event('change', {bubbles: true}));
            if (window.jQuery) window.jQuery(e).trigger('change'); }"""
        got = ""
        for attempt in range(3):
            if attempt == 0:
                page.click("#TenderReturnDate")
                page.fill("#TenderReturnDate", want)
            else:
                page.evaluate(js, ["#TenderReturnDate", want])
            page.keyboard.press("Enter")           # accept it in the date picker
            _close_picker(page)
            page.wait_for_timeout(1200)
            got = page.input_value("#TenderReturnDate").strip()
            if got == want:
                return
        notes.append(f"Tender date: the page changed it to '{got}' (wanted '{want}') - please correct it.")
        _flag(page, "#TenderReturnDate")
    step("Tender date", tender, "#TenderReturnDate")
    if d.get("tender_note"):
        notes.append("Tender date: " + d["tender_note"] + f" (set to {d['tender_text']}).")

    # Site (last, as on the form).
    def pick_site():
        name = d.get("site_name", "")
        if not name:
            raise ValueError("no site name")
        _wait_option(page, "#FKSiteAddressID", timeout=6000)
        opts = page.eval_on_selector_all(
            "#FKSiteAddressID option", "o=>o.filter(x=>x.value!=='').map(x=>[x.value,x.text.trim()])")
        value, fuzzy = _best_site(name, opts)
        res = "nooption"
        if value:
            res = page.evaluate("""([sel, v]) => {
                const e = document.querySelector(sel); e.value = v;
                e.dispatchEvent(new Event('input', {bubbles: true}));
                e.dispatchEvent(new Event('change', {bubbles: true}));
                if (window.jQuery) window.jQuery(e).trigger('change');
                return 'ok'; }""", ["#FKSiteAddressID", value])
            if fuzzy:
                notes.append("Site: closest match chosen (sheet spelling differs) - please check it.")
        if res == "ok":
            return
        if opts:                       # list loaded, site genuinely not in it
            near = sorted(opts, key=lambda o: -difflib.SequenceMatcher(None, _key(name), _key(o[1])).ratio())[:3]
            notes.append("Site not found on the system. Nearest entries: " + "; ".join(t for _, t in near))
            _add_site(page, d, notes)
            return
        # Not in the list up front (search-as-you-type box): open the widget and type.
        page.evaluate("() => { const a=document.activeElement; if(a) a.blur(); }")
        try:
            page.focus("#FKSiteAddressID", timeout=2000)   # same as the old flow: focus, type name, Enter
        except Exception:
            pass
        for sel in ("#FKSiteAddressID + .select2-container", "#FKSiteAddressID ~ .select2-container",
                    "#FKSiteAddressID + .chosen-container", "#FKSiteAddressID"):
            loc = page.locator(sel).first
            if loc.count():
                loc.click(force=True, timeout=3000)
                break
        page.wait_for_timeout(800)
        # Only type if the cursor is NOT in one of our other fields.
        bad = page.evaluate("""() => { const a=document.activeElement;
            return !a || ['TenderReturnDate','ContractDescription','Forename','Surname',
              'MobileNumber','EmailAddress'].includes(a.id); }""")
        if bad:
            raise RuntimeError("site box did not take focus")
        page.keyboard.type(name, delay=50)
        page.wait_for_timeout(800)
        page.keyboard.press("Enter")
        page.wait_for_timeout(300)
        if not page.eval_on_selector("#FKSiteAddressID", "e=>e.value"):
            raise RuntimeError("site not selected")
    try:
        pick_site()
    except Exception as e:
        notes.append(f"Site: not selected - please choose the site yourself ({type(e).__name__}: {str(e)[:150]}).")
        _flag(page, "#FKSiteAddressID")

    for key, label in (("title", "Project title"), ("site_name", "Site name"),
                       ("contact", "Contact"), ("email", "Email"), ("phone", "Phone")):
        if not d.get(key):
            notes.append(f"{label} not found on the front sheet.")
    page.bring_to_front()
    return notes


class Filler:
    """Owns the browser on one dedicated thread (Playwright needs that)."""

    def __init__(self):
        self.q = queue.Queue()
        self.ctx = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def submit(self, data, on_done):
        self.q.put((data, on_done))

    def _open(self, pw):
        PROFILE.mkdir(parents=True, exist_ok=True)
        return pw.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=False, no_viewport=True,
            args=["--start-maximized"])

    def _run(self):
        with sync_playwright() as pw:
            while True:
                data, on_done = self.q.get()
                try:
                    try:
                        if self.ctx is None:
                            self.ctx = self._open(pw)
                        self.ctx.pages  # raises if the user closed Chrome
                    except Exception:
                        self.ctx = self._open(pw)
                    notes = fill_enquiry(self.ctx, data)
                    on_done(True, notes)
                except Exception as e:
                    self.ctx = None
                    on_done(False, [f"{type(e).__name__}: {str(e)[:200]}"])
