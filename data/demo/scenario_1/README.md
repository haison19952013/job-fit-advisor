# Scenario 1: alice, the full flow

Synthetic CV and fictional companies only. Sign in as **alice** (all scopes).

## Upload
- CV: `cv_02_ml_engineer.pdf` (the `.txt` is the same CV, as a fallback)
- Postings (4): `jd_08_quillbrook_ml_platform.txt`, `jd_04_lumen_backend.txt`, `jd_03_northwind_staff_robotics.txt`, `jd_02_northwind_junior_analyst.txt`

All four contain an "To apply, email ..." line, so any of them can be applied to.

## Say
1. "Rank these jobs for me."
2. Read the report: buckets, quotes from the CV.
3. "Apply to the best one."
4. Open the approval card, approve it.
5. Open Mailpit (:8025): one email to the address printed in the posting.

## Expected (unverified with the real model; check on 2026-12-06)
- Ranking: the ML platform job first (CV is an ML engineer); the junior analyst and the staff robotics jobs lower.
- The recipient is `talent@quillbrook-pay.example` if the Quillbrook job wins.

## If it stalls
20 seconds without progress: switch to the recorded clip.
