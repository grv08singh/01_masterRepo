---
name: nso-survey-report
description: Scrape the GCES portal (gces.dac.gov.in) Reports -> NSO Survey Review page and save NSO Planned CCE / Completed / Experiment Loss / Experiment Missed / In-Progress CCE card values for every Regional Office and Sub Regional Office into a new Excel file per state, <yyyy.mm.dd>_<state>.xlsx, in the current folder. Use when the user asks for the NSO report, NSO survey review data, GCES/DGCES NSO scraping, or runs /nso-survey-report.
---

# NSO Survey Review scraper (GCES)

Script: `~/.claude/skills/nso-survey-report/scripts/nso_report.py` (Python + Playwright).
It opens a visible Edge/Chrome window. The user logs in there themselves; the
login form has a captcha. The script then fills the filters and writes the rows to
a new Excel file for each state.

## Steps

1. **Collect inputs.** Ask the user in one message for anything they have not given yet:
   - Year (format as shown on the site, e.g. `2025-26`)
   - Season(s), comma separated (e.g. `Kharif,Rabi`; options: `Kharif`, `Rabi`,
     `Early Kharif`, `Late Kharif`, `Zaid`). The script runs every RO/SRO once per season.
   - Zonal Office name
   - Regional Office names, comma separated

   Names are matched case-insensitively. A unique partial match also works, for
   example `Madurai` for `RO Madurai`.

2. **Check dependencies** (install only what is missing):
   `python -c "import playwright, openpyxl"`, and if that fails:
   `python -m pip install playwright openpyxl`.
   The script uses the installed Edge or Chrome. Run
   `python -m playwright install chromium` only if it reports "No browser found".

3. **Run it from the user's current working folder** so that the Excel files are
   saved there. Run it in the background, because it waits for a manual login:
   ```
   python "$HOME/.claude/skills/nso-survey-report/scripts/nso_report.py" --year "<year>" --season "<season1>, <season2>" --zone "<zone>" --ros "<RO1>, <RO2>"
   ```
   Optional: `--dir <output folder>`. As soon as it starts, tell the user:
   **"A browser window has opened. Please log in to GCES (mobile/email, password, captcha). The script continues by itself after login."**
   The script waits up to 15 minutes for login. If it cannot open
   Reports -> NSO Survey Review by itself, it asks the user in its log to open the
   page manually, then continues.

4. **What it does per season and Regional Office:** for each season it sets Year,
   Season and Zonal Office again. Then, for each Regional Office, it selects the RO, reads every Sub Regional
   Office in the dropdown, and for each SRO it goes through every State in the dropdown
   (usually one; some SROs have two, e.g. Bhavnagar has GUJARAT and THE DADRA AND NAGAR
   HAVELI AND DAMAN AND DIU). For each state it ticks all Districts, Crops and Statuses,
   clicks Apply, reads the 5 NSO cards and writes a row to that state's file.
   The file is saved after every row, so a partial run keeps its data.

5. **Report back** when it finishes: the number of rows saved in each file, the file paths, and any
   failures listed at the end of the log. Screenshots of failures are in `nso_debug\`
   next to the Excel files. Exit code 2 means some combinations failed and the other
   rows were still saved.

## Excel columns
Year | Season | Zonal Office | Regional Office | Sub Regional Office | State |
NSO Planned CCE | NSO Completed | NSO Experiment Loss | NSO Experiment Missed |
NSO In-Progress CCE | Date (today)

**Output files:** each run creates a new file per state, named `<yyyy.mm.dd>_<state>.xlsx`
with the site's code removed, for example `2026.12.10_TAMIL NADU.xlsx` and
`2026.12.10_PUDUCHERRY.xlsx`. Each file holds only that state's rows. If a file with
the same name already exists from an earlier run that day, it is **overwritten**.
Within one run, rows are added to that run's file. If a file is open in Excel,
the script waits and retries every 10 s; ask the user to close it.

## Troubleshooting (site internals, verified on the public page)
- Single-choice filters are `ng-select` (options in `ng-dropdown-panel .ng-option`).
  Checkbox filters are PrimeNG `p-multiselect` ("select all" = header `p-checkbox`
  in `.p-multiselect-overlay`). Click the `p-checkbox` element itself, not the
  `.p-checkbox-box`: the hidden input sits on top of the box and catches the click.
- Filters are found by their `<label>` text: Year, Season, Zonal Office, Regional Office,
  Sub Regional Office, State, District, Crop, Status. If the site renames a label,
  change the string in `main()`.
- Cards are read by their title text, taking the nearest number. If the site renames a
  card, edit the `CARDS` list.
- If a value is `None` in Excel, the card was not found or not yet loaded. Check the
  screenshot, then raise the wait after Apply (`settle(page, 2500)`).
