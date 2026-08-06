## Phase A — SCAN (collect against the requirements)

1. Group the requirements by their mapped `system` using the taxonomy:
   `payroll` items go to the client's payroll provider; `intuit` items go to
   QuickBooks. Ask them directly, "Which payroll provider are you switching
   from — Paychex or Paylocity?" (never "which provider is [company] switching
   from"), and use that provider's connector for the exact navigation. (The
   ADP request text usually already says, e.g. "switching from Paychex" — don't
   re-ask if so.)
2. **Payroll provider** — use the matching connector for the report navigation:
   **Paychex** → `connectors/paychex_export.md`; **Paylocity** →
   `connectors/paylocity_export.md`. Present the export steps, tell the operator
   the drop folder, and after they confirm + drop files (use the matching
   connector name, `paychex-export` or `paylocity-export`):
   `python3 "$ADA_HOME/scripts/ledger.py" authorize --ledger ./.ada/ledger.jsonl --connector <provider>-export --scope <folder>`
   then `python3 "$ADA_HOME/scripts/enumerate.py" <folder> --connector <provider>-export --out ./.ada/candidates.jsonl`
   then `python3 "$ADA_HOME/scripts/pii_scan.py" --candidates ./.ada/candidates.jsonl --update`.
3. **QuickBooks** (`connectors/intuit.md`): after operator authorizes,
   `python3 "$ADA_HOME/scripts/ledger.py" authorize --ledger ./.ada/ledger.jsonl --connector intuit --scope <realm/company>`. Pull the
   read-only MCP tools, write each result to a file under a `qbo/` folder, then
   enumerate that folder with `--connector intuit` (append to candidates). For
   items the MCP can't serve (Chart of Accounts, journal entries), offer the
   operator the tiered choice (direct read API vs guided QBO export vs skip).
4. Classify each candidate against `taxonomy.yaml` — **metadata first**; read
   content only when ambiguous and the file is not `high` sensitivity. Your
   classification = a `checklist_id` for each candidate you propose.
