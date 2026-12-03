# Worker post-render body for a receipt-less vault pool clip (vendored)

`receiptless-pool-clip-body.json` is the exact body the Worker
(`rotational-posting-agent`, `control-plane-worker/src/scheduler/postRenderSubmission.js`)
sends the Lab for a finished `vault_pool` clip that has no producer receipt. It
carries `source_provenance: null` and the Worker's per-asset attestation
`source_origin: {kind: "vault_pool", source_sha256, r2_key: "videos/<sha>.mp4"}`.
Its page (`tt-tucker-reeves`) is NOT in `recipes/pool-supplied-pages.v1.json`.

`tests/test_pool_supplied_worker_contract.py` enqueues it and asserts the Lab
answers `queued`. That is the guard for gap #5 (12-03): a page that starts
taking pool clips must never again lose its posts because nobody added it to
the hand-kept list (Johnny's pages 11-19, Burnt Mill 11-20, BTL 11-24,
Miles 11-29 to 12-03).

REFRESH RULE: when the Worker's body shape changes, regenerate from the Worker
checkout:

    cd control-plane-worker
    POOL_ORIGIN_FIXTURE_OUT=/path/to/content-posting-lab/tests/fixtures/worker-source-origin/receiptless-pool-clip-body.json \
      node --test --test-name-pattern='^1\)' test/scheduler/poolClipPreparation.test.mjs

Written from Worker commit 1552b9f08 plus the `source_origin` change (F-POOL-ORIGIN-1203).
