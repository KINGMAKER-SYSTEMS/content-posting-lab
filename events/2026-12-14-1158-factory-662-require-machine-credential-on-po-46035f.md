time: [11:58] [12-14-26]
agent: [ocean-api]
worktree: [662-46035f]
type: [fix]
area: [backend]

POST /api/roster/dedup now depends on require_roster_auth like DELETE /api/roster/{id}:
unauthenticated calls get 401 (503 when no machine credential is configured) and the
roster file is left unchanged. Tests in tests/test_roster_credential_exposure.py cover
the refusal and the CONTROL_PLANE_TOKEN bearer path; tests/test_roster_api.py sends the
bearer on its dedup calls. The read-outside-lock behaviour of dedup is unchanged.
