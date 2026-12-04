# Crop evidence summary

Raw logs live only in `/Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/logs/`.
Paths below are relative to that directory. SHA-256 hashes cover exact stored bytes
(including compressed bytes for `.gz`). Counts are read from each log, not inferred.
Historical rows are archived observations, not verification of this head.

## Round-3 exact commands

Run from `repo/`, except A from the lane and M/M2 from `ext/main` (detached main
`4e64c9f`, new test files copied in). `P` in M/M2 is the absolute lane `.venv/bin/python`.

```sh
R: ../.venv/bin/python -m pytest -q tests/test_crop_round3.py
F: ../.venv/bin/python -m pytest -q tests/test_crop_round3.py tests/test_crop_rollback_pixels.py --basetemp=../ext/final-round3
B: ../.venv/bin/python -m pytest -q tests/test_crop_round3.py tests/test_crop_round2.py tests/test_crop_review.py tests/test_good_boy_crop.py tests/test_post_render_jobs.py tests/test_source_treatment.py tests/test_post_render.py tests/test_post_render_timed.py tests/test_post_render_timed_jobs.py tests/test_post_render_receipt_authentication.py tests/test_post_render_authority_corruption.py tests/test_post_render_nested_authority.py tests/test_post_render_dual_dedup.py tests/test_post_render_legacy_upgrade.py tests/test_pool_supplied_page_ids.py tests/test_pool_supplied_worker_contract.py --basetemp=../ext/full-round3
M: $P -m pytest -q tests/test_crop_round3.py tests/test_good_boy_crop.py -k 'round3 or warner_shaped'
M2: $P -m pytest -q tests/test_crop_round3.py tests/test_good_boy_crop.py tests/test_crop_rollback_pixels.py -k 'round3 or warner_shaped or off_after_saved_targets'
A: CONTENT_LAB_GOOD_BOY_CROP_ENABLED=1 .venv/bin/python verify_auth179.py
I: ../.venv/bin/python -c 'import app; print("app import passed")'
C: git diff --check 4e64c9f
```

R/red-before ran before production edits on `8024d22`: 24 failures and four
controls. R/green ran after fixes. F adds five real synthetic MP4/receipt/QA
preservation controls for the three editable pages, Petal and Warner-shaped input.
M/M2 are retrospective main comparisons: absent crop fields/columns account for
feature failures; they do not replace the defect-specific red run. Both existing
Warner byte controls pass on main. Only an absent renderer ffmpeg skips the fixture.

The two failed setup attempts are retained: `auth179-wrong-cwd.log` ran
`CONTENT_LAB_GOOD_BOY_CROP_ENABLED=1 ../.venv/bin/python ../verify_auth179.py`
from repo (wrong cwd); `main-all.log` ran M2 before copying its added test file
(wrong relative copy destination). Corrected A/M2 were rerun successfully as
checks, with M2 intentionally red for missing main features.

## Historical command sources

H0: [first report](https://github.com/KINGMAKER-SYSTEMS/content-posting-lab/blob/fd59ed1/REPORT.md), exact verification commands.
H1: [review-1 report](https://github.com/KINGMAKER-SYSTEMS/content-posting-lab/blob/afac141/REPORT.md), exact verification commands (named by log basename).
H2: [review-2 report](https://github.com/KINGMAKER-SYSTEMS/content-posting-lab/blob/8024d22/REPORT.md), exact verification commands (named by log basename).
Historical scripts and reports are also retained alongside the lane logs.
Cleanup logs are path inventories and `ollama ps`, not test runs. Import/check
logs record `import app` and `git diff --check`. An unknown historical command
must be recovered from the named report; historical counts are not rerun claims.

## Log manifest

| Lane log | Command/source | Result | SHA-256 |
| --- | --- | --- | --- |
| `archive/crop-review-1/auth-table.log` | H1 | 1 passed, 905 deselected | `9482fe30a701896391333364ae823530c70d9ff40e636c269f410ea1310e814b` |
| `archive/crop-review-1/auth179.log` | H1 | 6 checks passed: dependency discovery for both routes, anonymous malformed body, wrong identity, valid target, authenticated missing still | `57d838b25f1c444d4bf233a2728183fd4e578945856a3023bc1c1ae9ad940326` |
| `archive/crop-review-1/checks.log` | H1 | app import passed | `fe1644044298ab6dc1e2efa4ec20f8c03f9bd69fbab6b300d6f0a308d78ccb55` |
| `archive/crop-review-1/cleanup-review.log` | H1 | non-test check | `35ec5891c9e251b72484b8bd2f3071e2fb0e9bb780e0ec33087b0fe043123f46` |
| `archive/crop-review-1/crop-complete.log` | H1 | 46 passed | `70856710d0af0bcab9d2c9ac8fd6f05a2c082c882b196cf375d6ec25f24bc09c` |
| `archive/crop-review-1/durable-final.log` | H1 | 207 passed | `73a7ad3aaed7ec86b7797b09db3bff3174dbdaedd1cfc8a35237922e90e29a8d` |
| `archive/crop-review-1/historical/final-tests.log` | H0 | 510 passed | `e0c136cf072b1cce3091883181d10b54b3b49449eef2aa0cea211ecbf4887707` |
| `archive/crop-review-1/historical/focused.log` | H0 | 531 passed | `62c6e991d031bf167f37811354328d9c1acc1957ee12a38f723077c730bfa207` |
| `archive/crop-review-1/historical/red-final.log.gz` | H0 | 24 failed, 1 passed | `5a404ece5caa63b64362f9708a6f30a04e9d9c7a0767b57232133ad980810fdf` |
| `archive/crop-review-1/mutant-framing.log` | H1 | 2 failed, 1 passed, 18 deselected | `5451e907543b44d55509b61688a32183ae30bb648f6e0f053ddb856a95d8958f` |
| `archive/crop-review-1/mutant-framing.log.gz` | H1 | 2 failed, 1 passed, 18 deselected | `5f595c2f85d943157a5968aab4f72fe25e064f55ef521af9d7440ee01ed472b3` |
| `archive/crop-review-1/mutants.log` | H1 | 4 failed, 17 deselected | `cfa941b6c6da7c2231eda0e541493ce26cdc46c9ab0f4f1ec88ae0562548afed` |
| `archive/crop-review-1/mutants.log.gz` | H1 | 4 failed, 17 deselected | `8b3316a1ce6685e6695b5535e2fd5940594148b2a19a7ab388cc49f41ebd8f15` |
| `archive/crop-review-1/red-main-complete.log` | H1 | 44 failed, 2 passed | `78f939e2359ff395fc3ea6209fa835b6a8dd258e1da4612d52cfa82a207ec125` |
| `archive/crop-review-1/red-main-complete.log.gz` | H1 | 44 failed, 2 passed | `ded3f5e5729f2a29abc618f59723c0784c6bc3f88fae4f5efe2bee458791ad59` |
| `archive/crop-review-1/red-review.log` | H1 | 9 failed | `bb2f30c64515b898930005c698a7177223488de81fac77f954f5064c8faec57f` |
| `archive/crop-review-1/red-review.log.gz` | H1 | 9 failed | `ccc13454e0e779aee92df1304786b38bbb1b321e91a955e5154e4cb44e5b1f2a` |
| `archive/crop-review-1/red-worker.log` | H1 | 1 failed, 4 deselected | `30a1d1117f4debe81b38f1dbfff89cb9b05d38edc3345e8cf10b04863c832f04` |
| `archive/crop-review-1/red-worker.log.gz` | H1 | 1 failed, 4 deselected | `6b4e587567231faca24ae2ab4b6a699bf1fa7e13e4947fd98bbfbadbcdac8117` |
| `archive/crop-review-1/targeted-final.log` | H1 | 207 passed | `af6fb96c8d09ee50dfa188608a3572022c1e937da812e9fc41b9921bc0ae268e` |
| `archive/crop-review-1/verified-final.log` | H1 | 692 passed | `7ea2ee85c62f0accf48f3958cf0a170540982528ae13d92fdb02751bb3f651e5` |
| `archive/crop-review-1/worker-final.log` | H1 | 5 passed | `e9dbf6af786607c56ac5b14f4ff4f22be69812ddbbf1dd2592a7fbcfee691ba3` |
| `archive/crop-review-2/auth179-round2.log` | H2 | 6 checks passed: dependency discovery for both routes, anonymous malformed body, wrong identity, valid target, authenticated missing still | `57d838b25f1c444d4bf233a2728183fd4e578945856a3023bc1c1ae9ad940326` |
| `archive/crop-review-2/checks-round2.log` | H2 | app import passed | `c17195116dbfa64bb7db723cc83c0ad0d15c408be76a15358bb24c1ae066ed88` |
| `archive/crop-review-2/cleanup-round2.log` | H2 | non-test check | `21412c55edda3f94530836df6382fc5052d5ee19282ba22d72ed3b5fa7b25ef4` |
| `archive/crop-review-2/final-affected-round2.log` | H2 | 227 passed | `4eb10743e99dca63d9b358bff514101d2ea1dbac411d764a9096f9750d08f9b9` |
| `archive/crop-review-2/green-round2-final.log` | H2 | 12 passed | `609d82305a3c8bbc57c1071603ca1546fd7ef6a25d7a5f0868b4b106b7b43199` |
| `archive/crop-review-2/red-enable-round2.log` | H2 | 1 failed, 12 deselected | `f634bb3d438f069333718221d2ad3b5e80e777babe1d13aa29ba5090ac61ef2d` |
| `archive/crop-review-2/red-main-last-round2.log` | H2 | 58 failed, 8 passed | `009779541f3b5be549066cd7f3ae32f547dd9ef7ebddbd7e9196dd7ca5adb1e9` |
| `archive/crop-review-2/red-main-round2-final.log` | H2 | 12 failed | `2f94f167bb0ee2aa9903ab1b98bfbd94b5cb32831b68ce29a34673a1348c391a` |
| `archive/crop-review-2/red-prefix-final-round2.log` | H2 | 13 failed | `b4e15ef6f4219ddae77905febb4e2e25268840ff927bac151940e399c45e2b2a` |
| `archive/crop-review-2/red-prefix-round2.log` | H2 | 12 failed | `3223838cf0675feebda72c121e8e235afe1a770b2fe4370205c05a933647526b` |
| `archive/crop-review-2/red-round2-final.log` | H2 | 12 failed | `fb65b8699dd79dfd3c22c555da8a77bb4a8da9cf0f2a667ff3d2cf4ebecdc843` |
| `archive/crop-review-2/verified-round2.log` | H2 | 706 passed | `ca20a7f259545185994c327edbb40f7d7a5e24b5a4f3d17bf91965eed35d16b0` |
| `archive/crop-review-2/worker-round2.log` | H2 | 6 passed | `bc0c9e84e0093baefecb7c22d672be35158c4fa21fca2024e07dfcd566b47f5a` |
| `round3/auth179-wrong-cwd.log` | setup error above | setup error; no tests | `eea425c640a00d6b2d3d6bed81ab6a12763536450225b6c66f034ce98c998b8e` |
| `round3/auth179.log` | A | 6 checks passed: dependency discovery for both routes, anonymous malformed body, wrong identity, valid target, authenticated missing still | `57d838b25f1c444d4bf233a2728183fd4e578945856a3023bc1c1ae9ad940326` |
| `round3/checks.log` | C | exit 0 | `75a81957ccdbaa7c5612ff5a23bb399d30aa3e122096e167772a08c5bdd9cde5` |
| `round3/cleanup.log` | path removal + ollama ps | non-test check | `80dae939a117cb0c04d09fb8b5e0ab04bf40fe01cd7cfa48c608a5253e787b45` |
| `round3/final-regressions.log` | F | 33 passed | `3eb96b80aebf738c7754e5e2c5dd8c1f6963aa9dd279c9a7fe298bc59f7d8b14` |
| `round3/full.log` | B | 735 passed | `acb0319287d37f2ce9390bf65f02a018844998270851fb1849fe79723852676f` |
| `round3/green.log` | R | 28 passed | `0f64789b1d3a75ed9f020f67135c1fab331b9111e0dedaae42c6b6dda848ca8c` |
| `round3/import.log` | I | app import passed | `c17195116dbfa64bb7db723cc83c0ad0d15c408be76a15358bb24c1ae066ed88` |
| `round3/main-all.log` | M2 (setup error) | setup error; no tests | `fdcce5b1ce9d9851f0339712507a1576f99c71e19dce226184000e1b75b1938b` |
| `round3/main-comparison.log` | M | 25 failed, 5 passed, 24 deselected | `7093ce764f867adfdd1d2f8df1290b502c40c895637c791e0869d13eac88902b` |
| `round3/main-final.log` | M2 | 30 failed, 5 passed, 24 deselected | `abeebc7cc75ec10a21ff98935f30765d8297d3c9189d4116c790fd10a7637125` |
| `round3/red-before.log` | R (before fix) | 24 failed, 4 passed | `e34b66829376eb98d71eb0f2a4356bc694b667c2a86e0ff20c2ec7808590e87e` |
