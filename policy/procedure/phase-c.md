## Phase C — PACKAGE

1. `python3 "$ADA_HOME/scripts/package.py" --ledger ./.ada/ledger.jsonl --candidates ./.ada/candidates.jsonl
   --taxonomy "$ADA_HOME/taxonomy.yaml" --out ./ada_package`
   This stages **only** ledger-approved files (hash-matched), and emits
   `manifest.json`, `gap_report.md`, and a copy of the ledger. When requirements
   exist, the gap report measures **collected vs. requested** and annotates each
   unmet requirement with its taxonomy source hint (where to get it).
2. Show the operator the gap report. Remind them: **they** transmit `ada_package/`
   to ADP via the agreed secure channel — ADA does not send it.
3. If the package contains `high`-sensitivity files, restate the secure-channel
   reminder explicitly.
