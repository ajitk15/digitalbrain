# Claude handover after Run 17

Act as the release engineer for Digital Brain on Windows desktop. Execute the available work now. Keep the feature freeze. The goal is to get a release owner to a defensible decision on one restricted pilot. Stop the numbered development cycle.

## Starting point

Read RUN17_ENTERPRISE_REVALIDATION.md and ENTERPRISE_ACTIONS.csv in the project root. Use revalidation/gates.json, revalidation/tools/gates.py and existing test and exercise tools as the acceptance criteria. Exclude the documentation folder. Prior CI passed on 5c02ff3. Additional working-tree changes include a Windows launcher mode switch and admin panel. The previous 42 local setup tests covered that working copy. CI covered the commit only. Record the actual revision and local differences before claiming coverage.

The last local check showed 119 engineering confirmations, 0 of 14 enterprise requirements met and 0 attested. Evidence may be held privately. Preserve existing edits and prior results. Keep private reports, credentials, names, reviewer identities and decision records outside Git. Do not change policy, thresholds, approvals, tracker status or existing deployment settings to obtain a pass.

## Execute in order

1. Record git status, HEAD and the revision under test. Check whether an authorized private evidence location and target environment are available. Use existing authorized read access only. Otherwise use the local evidence folder as a baseline. Run these read-only checks from the repository root in PowerShell.

   ```powershell
   $python = '.\.venv\Scripts\python.exe'
   $folder = 'revalidation/evidence'
   & $python revalidation/tools/gates.py $folder
   & $python revalidation/tools/gates.py $folder --bind A10
   & $python revalidation/tools/gates.py $folder --template B9
   & $python revalidation/tools/gates.py $folder --template D4
   ```

   Substitute an authorized private folder when supplied. Empty forms are instructions only. Keep them out of evidence. Record missing, rejected, attested and confirmed results separately. Investigate tool errors separately from an expected no-go.

2. **A10 — prepare the data owner's decision.** Read revalidation/A10-metadata-visibility-rule.md. Confirm that the described behavior still matches the current implementation and run the relevant disclosure and permission tests. Show the policy version and computed digest. Explain whether hidden records can be inferred and when an owner's sharing declaration replaces per-user checks. Draft a short approve-or-revise request including scope and expiry. Flag mismatches before asking for signature. Leave approval to the data owner.

3. **B9 — measure actual permission expiry.** Check the effective recheck and expiry values. Enterprise defaults are 12 and 24 hours respectively. Local overrides can persist. Ask the data owner for an explicit positive cap of at most 72 hours covering each applicable connector. In an authorized target deployment run `python manage.py permission_rate --hours --json B9-permission-windows.json` from a fresh private output location. Verify environment, build, actual values and signed limit. A local development result, admin label or Compose default cannot close B9. If target access is missing, provide the operator command and the exact missing inputs.

4. **D4 and D5 — prepare one recovery exercise.** Inspect existing recovery_drill.py, restore_drill.py and drill_steps.py under revalidation/tools. Supply commands verified against current help, required inputs, expected reports, abort conditions and rollback steps. Use only an explicitly authorized isolated staging target with representative PostgreSQL 16 data, backups, WAL, originals and key access. Have operations time lost-server recovery and point-in-time restore, compare the complete manifest and test application access. D4 requires recovery within 60 minutes and data loss at most 15 minutes. Collect D4-recovery.json and D4-restore-check.json. Capture standby promotion, restart, rollback and post-transition checks for D5 separately. No production disruption or destructive drill without explicit authorization.

5. **Prepare the pilot decision.** Require A10, B9 and D4 confirmation, the release owner's decision, approved data, classified connectors and named owners. Scope one organization, 3–5 applications, two owners per app and 30–50 participants. Arrange baseline timing of at least three tasks before onboarding. Record HOLD if any prerequisite is missing. Departmental and enterprise rollout stay on hold.

## Parallel work for the remaining ten requirements

Use the CSV for exact owners, report names and thresholds. For every row identify the next executable action, evidence source and any required authorization. Reuse existing kits. Do not start external tests, spend money or send requests without authorization.

- D6 and E11 — recover authorized original monitoring logs and usability sheets if available. Regenerate with availability/5 and usability/4. Otherwise schedule 30 days of external monitoring and observed desktop sessions with at least 10 real users.
- A9 and B10 — arrange delegated SharePoint and ServiceNow tests and a bounded Jira run of at least 200 checks on approved tenants.
- G2 and G3 — obtain the signed workload and run peak, double peak, burst, recovery and noisy-neighbour tests on representative PostgreSQL and Redis infrastructure. Keep CI measurements separate.
- F3 and F6 — verify the independent question inventory and reviewer counts. Prior baseline was 16 drafts, zero reviewed. Require 500 reviewed questions including at least 80 held out. Freeze the digest before authorized live evaluation. Keep the 16-question regression score separate. No synthetic reviewer decisions.
- H5 and H6 — coordinate a 4–6 week pilot after release approval and independent security and privacy reviews. Require retest evidence for findings and zero open critical or high issues.

## Deliver and stop

Write one concise, sanitized ENTERPRISE_PILOT_STATUS.md at the project root. Lead with the pilot decision and the change in confirmed count out of 14. Include a row per gate with evidence checked, result, blocker, next owner and action. Include the A10 decision text, B9 operator instructions and D4/D5 exercise steps. End with one consolidated list of decisions, access or dates needed from Ajit. Keep completed copies of the assignment register private.

If you find a reproducible implementation defect that blocks acceptance, isolate it, add a failing regression test, apply the smallest safe correction, rerun affected tests and verify CI on the exact revision when available. Report any untested changes. Do not generate more tooling or rewrite working features to compensate for missing external evidence. If only human actions remain, deliver the status and stop. Recheck when evidence arrives.
