"""
GCES (https://gces.dac.gov.in) - NSO Survey Review scraper.

Opens a visible browser, waits for YOU to log in, then goes to
Reports -> NSO Survey Review. For every Regional Office given and every
Sub Regional Office in its dropdown, it sets the filters, clicks Apply, reads
the NSO cards and appends one row to NSO_Report.xlsx.

Usage:
  python nso_report.py --year 2025-26 --season "Kharif, Rabi" --zone "Chennai" \
                       --ros "RO Chennai, RO Madurai" [--dir <output folder>]

Each run writes a new file per state, <yyyy.mm.dd>_<state>.xlsx (for example
2026.12.10_TAMIL NADU.xlsx). A same-day file from an earlier run is overwritten.

Any argument that is left out is asked for on the console.
Needs: pip install playwright openpyxl   (uses the installed Edge/Chrome)
"""
import argparse
import datetime as dt
import os
import re
import sys
import time

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
except Exception:
    pass

URL = "https://gces.dac.gov.in/#/"
CARDS = [
    "NSO Planned CCE",
    "NSO Completed",
    "NSO Experiment Loss",
    "NSO Experiment Missed",
    "NSO In-Progress CCE",
]
HEADERS = ["Year", "Season", "Zonal Office", "Regional Office", "Sub Regional Office",
           "State"] + CARDS + ["Date"]
WIDGETS = "ng-select, p-multiselect, p-select, p-dropdown, select"
LOGIN_TIMEOUT_S = 15 * 60


def log(msg):
    print(f"[{dt.datetime.now():%H:%M:%S}] {msg}", flush=True)


def norm(s):
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def settle(page, extra_ms=600):
    """Wait until the app stops making network calls (data loaded)."""
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except PWTimeout:
        pass
    page.wait_for_timeout(extra_ms)


# --------------------------------------------------------------------- widgets
def widget(page, label):
    """Locate the dropdown that belongs to the filter label `label`."""
    xp = (f"xpath=//label[normalize-space(translate(., '*:', ''))="
          f"'{label}']")
    lab = page.locator(xp).first
    lab.wait_for(state="attached", timeout=30000)
    box = lab.locator(
        "xpath=ancestor::*[.//ng-select or .//p-multiselect or .//p-select "
        "or .//p-dropdown or .//select][1]")
    return box.locator(WIDGETS).first


def kind(w):
    tag = w.evaluate("e => e.tagName.toLowerCase()")
    cls = w.get_attribute("class") or ""
    if tag == "ng-select":
        return "ng-multi" if "ng-select-multiple" in cls else "ng"
    if tag == "p-multiselect":
        return "p-multi"
    if tag in ("p-select", "p-dropdown"):
        return "p-single"
    return "native"


def _open(page, w, k):
    """Open the dropdown and return a locator for its option elements."""
    if k.startswith("ng"):
        w.locator(".ng-select-container").click()
        panel = page.locator("ng-dropdown-panel").last
        panel.wait_for(state="visible", timeout=10000)
        return panel.locator(".ng-option:not(.ng-option-disabled)")
    ov = page.locator(".p-multiselect-overlay, .p-select-overlay, "
                      ".p-dropdown-panel").last
    for attempt in range(4):
        if not ov.is_visible():
            w.click()
        try:
            ov.wait_for(state="visible", timeout=3000)
            break
        except PWTimeout:
            if attempt == 3:
                raise
            page.mouse.click(2, 2)
            page.wait_for_timeout(700)
    return ov.locator("li[role=option]")


def _close(page):
    page.keyboard.press("Escape")
    page.wait_for_timeout(700)


def options(page, label, wait_s=20):
    """Return the option texts of a dropdown (waits for them to load)."""
    w = widget(page, label)
    k = kind(w)
    if k == "native":
        return [t.strip() for t in w.locator("option").all_inner_texts()
                if t.strip() and not t.lower().startswith("select")]
    end = time.time() + wait_s
    texts = []
    while True:
        opts = _open(page, w, k)
        page.wait_for_timeout(400)
        texts = [t.strip() for t in opts.all_inner_texts() if t.strip()]
        _close(page)
        if texts or time.time() > end:
            return texts
        page.wait_for_timeout(1000)


def _match(wanted, available):
    """Exact (case-insensitive) match first, then a unique partial match."""
    n = norm(wanted)
    exact = [a for a in available if norm(a) == n]
    if exact:
        return exact[0]
    part = [a for a in available if n in norm(a) or norm(a) in n]
    if len(part) == 1:
        return part[0]
    raise ValueError(f"'{wanted}' not found. Available: {available}")


def select_one(page, label, value):
    """Pick one value in a single-choice dropdown. Returns the text chosen."""
    w = widget(page, label)
    k = kind(w)
    if k == "native":
        avail = options(page, label)
        choice = _match(value, avail)
        w.select_option(label=choice)
        settle(page)
        return choice
    avail = options(page, label)
    if not avail:
        raise ValueError(f"Dropdown '{label}' has no options")
    choice = _match(value, avail)
    opts = _open(page, w, k)
    page.wait_for_timeout(300)
    texts = [t.strip() for t in opts.all_inner_texts()]
    opts.nth(texts.index(choice)).click()
    settle(page)
    return choice


def select_all(page, label):
    """Tick every value in a checkbox (multi) dropdown. Returns count."""
    w = widget(page, label)
    k = kind(w)
    if k in ("ng", "p-single", "native"):
        raise ValueError(f"'{label}' is not a multi-select dropdown")
    end = time.time() + 20
    while True:  # wait for the options to load
        opts = _open(page, w, k)
        page.wait_for_timeout(400)
        n = opts.count()
        if n or time.time() > end:
            break
        _close(page)
        page.wait_for_timeout(1000)
    if n == 0:
        _close(page)
        log(f"   ! '{label}' has no options")
        return 0

    if k == "p-multi":
        ov = page.locator(".p-multiselect-overlay").last
        flt = ov.locator("input.p-multiselect-filter")
        if flt.count() and flt.input_value():
            flt.fill("")
        head = ov.locator(".p-multiselect-header p-checkbox, "
                          ".p-multiselect-header .p-checkbox").first
        if head.count():
            if head.get_attribute("data-p-checked") != "true" and \
                    "p-checkbox-checked" not in (head.get_attribute("class") or ""):
                head.click()
                page.wait_for_timeout(300)
        else:  # no "select all" box: click each unticked option
            for i in range(opts.count()):
                o = opts.nth(i)
                if o.get_attribute("aria-selected") != "true":
                    o.click()
        _close(page)
    else:  # ng-select multiple
        _close(page)
        for _ in range(500):
            opts = _open(page, w, k)
            page.wait_for_timeout(200)
            todo = page.locator("ng-dropdown-panel").last.locator(
                ".ng-option:not(.ng-option-disabled):not(.ng-option-selected)")
            if todo.count() == 0:
                break
            todo.first.click()
        _close(page)
    settle(page)
    return n


# ----------------------------------------------------------------------- cards
CARD_JS = r"""
(titles) => {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
  const visible = e => e.getClientRects().length > 0;
  const els = Array.from(document.querySelectorAll('body *')).filter(visible);
  const out = {};
  for (const t of titles) {
    const want = norm(t);
    let hits = els.filter(e => norm(e.innerText) === want &&
        Array.from(e.children).every(c => norm(c.innerText) !== want));
    if (!hits.length)
      hits = els.filter(e => norm(e.innerText).startsWith(want) &&
          norm(e.innerText).length < want.length + 25 && e.children.length === 0);
    let val = null;
    for (const h of hits) {
      let a = h.parentElement;
      for (let d = 0; d < 4 && a && val === null; d++, a = a.parentElement) {
        const txt = a.innerText.replace(h.innerText, ' ');
        const m = txt.match(/-?\d[\d,]*(\.\d+)?/);
        if (m) val = m[0];
      }
      if (val !== null) break;
    }
    out[t] = val;
  }
  return out;
}
"""


def read_cards(page, titles=CARDS):
    raw = page.evaluate(CARD_JS, titles)
    vals = {}
    for t in titles:
        v = raw.get(t)
        if v is None:
            vals[t] = None
            continue
        v = v.replace(",", "")
        try:
            vals[t] = float(v) if "." in v else int(v)
        except ValueError:
            vals[t] = v
    return vals


# ----------------------------------------------------------------------- excel
def out_file(out_dir, state):
    """<yyyy.mm.dd>_<state>.xlsx, e.g. 2026.12.10_TAMIL NADU.xlsx"""
    name = re.sub(r"\s*\(\d+\)\s*$", "", state).strip()   # drop the site code "(33)"
    name = re.sub(r'[\\/:*?"<>|]+', "_", name) or "UNKNOWN"
    return os.path.join(out_dir, f"{dt.date.today():%Y.%m.%d}_{name}.xlsx")


def append_row(path, row, fresh=False):
    """fresh=True starts a new file, replacing one left by an earlier run."""
    if os.path.exists(path) and not fresh:
        wb = load_workbook(path)
        ws = wb.active
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "NSO Report"
        ws.append(HEADERS)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="305496")
            c.alignment = Alignment(horizontal="center", vertical="center",
                                    wrap_text=True)
        for i, h in enumerate(HEADERS, 1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = \
                max(12, len(h) + 4)
        ws.freeze_panes = "A2"
    ws.append(row)
    ws.cell(ws.max_row, len(HEADERS)).number_format = "DD-MM-YYYY"
    while True:
        try:
            wb.save(path)
            return
        except PermissionError:
            log(f"!! Cannot write {path} - is it open in Excel? Close it; "
                "retrying in 10 s ...")
            time.sleep(10)


# ------------------------------------------------------------------ navigation
def launch(p):
    for ch in ("msedge", "chrome", None):
        try:
            b = p.chromium.launch(channel=ch, headless=False,
                                  args=["--start-maximized"]) if ch else \
                p.chromium.launch(headless=False, args=["--start-maximized"])
            log(f"Browser: {ch or 'bundled chromium'}")
            return b
        except Exception:
            continue
    raise RuntimeError("No browser found. Run: python -m playwright install chromium")


def login(page):
    page.goto(URL, wait_until="domcontentloaded", timeout=90000)
    settle(page, 1500)
    try:
        page.get_by_role("button", name=re.compile(r"^\s*login\s*$", re.I)).first.click()
    except Exception:
        page.get_by_text("Login", exact=True).first.click()
    log(">>> Please log in in the browser window (waiting up to 15 minutes) ...")
    marker = page.get_by_text(re.compile(r"^\s*(Reports|Logout|Log out|Sign out)\s*$",
                                         re.I)).first
    marker.wait_for(state="visible", timeout=LOGIN_TIMEOUT_S * 1000)
    settle(page, 1500)
    log("Login detected.")


def goto_report(page):
    try:
        page.get_by_text("Reports", exact=True).first.click()
        page.wait_for_timeout(800)
        item = page.get_by_text("NSO Survey Review", exact=True).first
        if not item.is_visible():
            page.get_by_text("Reports", exact=True).first.hover()
            page.wait_for_timeout(800)
        item.click()
    except Exception as e:
        log(f"Could not open the menu automatically ({e.__class__.__name__}).")
        log(">>> Please open Reports -> NSO Survey Review yourself; waiting ...")
    page.locator("xpath=//label[normalize-space(translate(., '*:', ''))="
                 "'Zonal Office']").first.wait_for(state="visible",
                                                   timeout=10 * 60 * 1000)
    settle(page, 1500)
    log("NSO Survey Review page is open.")


# ------------------------------------------------------------------------ main
def ask(v, prompt):
    return v if v else input(prompt).strip()


def split_list(text):
    """'(Kharif, Rabi)' -> ['Kharif', 'Rabi']"""
    return [x.strip(" ()[]\"'") for x in text.strip(" ()[]").split(",")
            if x.strip(" ()[]\"'")]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year")
    ap.add_argument("--season")
    ap.add_argument("--zone")
    ap.add_argument("--ros", help="comma separated Regional Office names")
    ap.add_argument("--dir", default=os.getcwd(),
                    help="folder for the Excel files (default: current folder)")
    a = ap.parse_args()

    year = ask(a.year, "Year (e.g. 2025-26): ").strip("() ")
    seasons = split_list(ask(a.season, "Season(s), comma separated (e.g. Kharif,Rabi): "))
    zone = ask(a.zone, "Zonal Office: ").strip("() ")
    ros = split_list(ask(a.ros, "Regional Offices (comma separated): "))
    out = os.path.abspath(a.dir)
    os.makedirs(out, exist_ok=True)
    debug_dir = os.path.join(out, "nso_debug")
    written = {}  # file path -> rows written in this run
    log(f"Output folder: {out}  (one file per state: "
        f"{dt.date.today():%Y.%m.%d}_<state>.xlsx)")

    saved, failed = 0, []
    with sync_playwright() as p:
        browser = launch(p)
        ctx = browser.new_context(no_viewport=True)
        page = ctx.new_page()
        page.set_default_timeout(30000)
        login(page)
        goto_report(page)

        for season in seasons:
            try:
                year_t = select_one(page, "Year", year)
                season_t = select_one(page, "Season", season)
                zone_t = select_one(page, "Zonal Office", zone)
            except Exception as e:
                log(f"!! Season '{season}': {e}")
                failed.append((season, "", "", str(e).splitlines()[0]))
                continue
            log(f"===== Year={year_t} | Season={season_t} | Zonal Office={zone_t}")
            s, f = run_season(page, year_t, season_t, zone_t, ros, out, debug_dir,
                              written)
            saved += s
            failed += f
        browser.close()

    log(f"DONE. {saved} row(s) saved:")
    for path, n in written.items():
        log(f"   {n:>4} row(s) -> {path}")
    if failed:
        log(f"{len(failed)} failure(s):")
        for f in failed:
            log(f"   - {f}")
    return 0 if not failed else 2


def run_season(page, year_t, season_t, zone_t, ros, out, debug_dir, written):
    saved, failed = 0, []
    for ro in ros:
        try:
            ro_t = select_one(page, "Regional Office", ro)
        except Exception as e:
            log(f"!! Regional Office '{ro}': {e}")
            failed.append((season_t, ro, "", str(e).splitlines()[0]))
            continue
        sros = options(page, "Sub Regional Office")
        log(f"RO {ro_t}: {len(sros)} Sub Regional Office(s) {sros}")
        for sro in (sros or [None]):
            try:
                select_one(page, "Regional Office", ro_t)
                if sro is not None:
                    select_one(page, "Sub Regional Office", sro)
                states = options(page, "State")
                if not states:
                    raise ValueError("State dropdown is empty")
                if len(states) > 1:
                    log(f"   {sro}: {len(states)} states, doing each: {states}")
            except Exception as e:
                fail(page, failed, debug_dir, season_t, ro_t, sro, None, e)
                continue
            for i, state in enumerate(states):
                try:
                    if i > 0:  # start clean for the next state of the same SRO
                        select_one(page, "Regional Office", ro_t)
                        if sro is not None:
                            select_one(page, "Sub Regional Office", sro)
                    state_t = select_one(page, "State", state)
                    nd = select_all(page, "District")
                    nc = select_all(page, "Crop")
                    ns = select_all(page, "Status")
                    page.get_by_role("button", name=re.compile(r"^\s*apply\s*$", re.I)) \
                        .first.click()
                    settle(page, 2500)
                    vals = read_cards(page)
                    if all(v is None for v in vals.values()):
                        settle(page, 4000)
                        vals = read_cards(page)
                    row = [year_t, season_t, zone_t, ro_t, sro or "", state_t] + \
                          [vals[c] for c in CARDS] + [dt.date.today()]
                    path = out_file(out, state_t)
                    append_row(path, row, fresh=path not in written)
                    written[path] = written.get(path, 0) + 1
                    saved += 1
                    log(f"   + {sro or '-'} | {state_t} | districts={nd} crops={nc} "
                        f"status={ns} | " +
                        ", ".join(f"{c.replace('NSO ', '')}={vals[c]}" for c in CARDS))
                except Exception as e:
                    fail(page, failed, debug_dir, season_t, ro_t, sro, state, e)
    return saved, failed


def fail(page, failed, debug_dir, season_t, ro_t, sro, state, e):
    """Log a failed combination, keep a screenshot, and close any open dropdown."""
    log(f"!! {season_t} / {ro_t} / {sro} / {state or '-'}: {e}")
    failed.append((season_t, ro_t, sro, state, str(e).splitlines()[0]))
    try:
        os.makedirs(debug_dir, exist_ok=True)
        safe = re.sub(r"[^\w-]+", "_", f"{season_t}_{ro_t}_{sro}_{state or ''}")
        page.screenshot(path=os.path.join(debug_dir, f"{safe}.png"))
    except Exception:
        pass
    _close(page)


if __name__ == "__main__":
    sys.exit(main())
