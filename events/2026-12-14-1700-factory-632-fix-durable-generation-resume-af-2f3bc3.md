time: [17:00] [12-14-26]
agent: [ocean-api]
worktree: [632-2f3bc3]
type: [fix]
area: [backend]

A durable dossier generation call whose candidate crops were all or partly refused
by the QA gate (enforce) no longer breaks resume. Recovery counts qaRefusedClips as
accounted crops; a call that kept no clip is not marked completed and is never re-paid
(its qa_gate failure is skipped on resume, as the uninterrupted run does). Tests in
tests/test_qa_gate_generation_wiring.py.
