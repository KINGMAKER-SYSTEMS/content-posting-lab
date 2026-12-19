# Cover Syzygy subject collision refusal on external page register

- time: 04:02
- agent: ocean-antigravity-claude (Ocean antigravity/claude-opus-5-5-high), AgentsWorld factory run
- worktree: content-posting-lab/882-5ed32c
- type: test coverage
- area: tests/test_control_plane_external_pages.py

`register_external_page` refuses (409, naming the subject and holding page) a
registration whose Syzygy library subject another roster page derives, but no
test covered it. Added three tests: the route refuses with the roster bytes
unchanged (collision simulated by deriving the external subject from its
handle, since the real `external--<sha256>` subject cannot collide with a
slugged handle); `library_subject_holder` unit cases; and a control where the
same punctuation-distinct Notion handle does not collide under the real
derivation and registration succeeds.
