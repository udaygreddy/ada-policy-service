## Phase B.5 — COVERAGE (cross-document, before packaging)

After all approvals, judge the `coverage` checks in
[validations.yaml](validations.yaml) across the whole approved set:

1. Compute the expected check dates:
   `python3 "$ADA_HOME/scripts/validate.py" --expected-check-dates
   --frequency <facts.payroll_frequency> --anchor <facts.anchor_check_date>`
   and verify a register/report exists per expected date; check companions
   (SUI/SIT with each 941, DD routing info, garnishment orders, PTO tracker,
   state extras) per the coverage entries and recorded facts.
2. **Every miss becomes a derived requirement** so it lands in the gap report
   with exact instructions — e.g.
   `python3 "$ADA_HOME/scripts/requirements.py" add --ledger ./.ada/ledger.jsonl --reqs ./.ada/requirements.jsonl
   --req-id <Rn> --text "Payroll register for check date 2026-05-16"
   --source-kind manual --source-ref coverage-check --taxonomy-id 3c.payroll_register
   --expected-doc-type payroll_register --expected-period "2026-05-16..2026-05-16"`
3. Tell the operator what's missing and how to get it (provider connector
   navigation) — the goal is that they fix gaps NOW, not after ADP bounces the
   package.
