# Round-2 verification

Run from lane /Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop using its .venv.
External scratch: ext -> /Volumes/OWC-Envoy-Ultra/ec/1204-gb-lab-crop-round2.
REPORT.md at repo root gives full commands, sequencing, results and limits.

- red-round2-final.log: initial twelve cases red on starting branch before code edits.
- red-main-round2-final.log: twelve cases red on pinned main 4e64c9f before code edits.
- red-prefix-round2.log: corrected initial twelve cases replayed red on afac141.
- green-round2-final.log: those twelve green after fixes.
- red-enable-round2.log: additional off-to-on job-fence regression red before its fix.
- red-prefix-final-round2.log: final thirteen-case file red on afac141.
- red-main-last-round2.log: final crop/review/Worker files on main; missing feature
  failures are distinct from the exact-defect red evidence on afac141.
- verified-round2.log: broader affected suites, before the final enqueue-only
  page-identity correction; exact command in verify-round2.sh.
- final-affected-round2.log: crop/source/jobs/Worker rerun after that correction.
- worker-round2.log: old/enabled Worker fixtures, six passes.
- auth179-round2.log: six pinned middleware component checks, NOT full #179 suite.
  Exact command: CONTENT_LAB_GOOD_BOY_CROP_ENABLED=1 .venv/bin/python verify_auth179.py
  The script is in ../crop-review-1/ and the lane; requires pinned origin/pr179 object.
- checks-round2.log: app import and git diff --check.
- cleanup-round2.log: removed lane-owned scratch/worktrees/caches and final models check.

Full red logs are plain text, including tracebacks. Prior compressed evidence has
plain siblings under ../crop-review-1 too. No real customer media is in evidence.

Final manifest: AFTER the last commit, with clean checkout, run:
.venv/bin/python repo/docs/evidence/crop-review-2/make_manifest.py > environment-final.json
Publish this exact JSON in draft PR #548's body. It pins the full delivered head,
base, auth revision, runtime versions, source/test/report/log hashes. It deliberately
lives outside the commit whose own hash it records. Do not commit afterward;
if head changes, regenerate the manifest and replace the PR's manifest.

Readable logs preserve original traceback whitespace. A scoped .gitattributes
rule suppresses whitespace warnings for these proof logs only; source checks stay on.
