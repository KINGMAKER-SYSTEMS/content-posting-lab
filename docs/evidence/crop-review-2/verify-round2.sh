#!/bin/sh
set -eu
cd repo
../.venv/bin/python -m pytest -q tests/test_crop_round2.py tests/test_crop_review.py tests/test_good_boy_crop.py tests/test_post_render_jobs.py tests/test_source_treatment.py tests/test_post_render.py tests/test_post_render_timed.py tests/test_post_render_timed_jobs.py tests/test_post_render_receipt_authentication.py tests/test_post_render_authority_corruption.py tests/test_post_render_nested_authority.py tests/test_post_render_dual_dedup.py tests/test_post_render_legacy_upgrade.py tests/test_pool_supplied_page_ids.py tests/test_pool_supplied_worker_contract.py --basetemp=../ext/verified-round2
