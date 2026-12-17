time: [07:16] [12-13-26]
agent: [ocean-glm]
worktree: [retire-marked-masters-1213b]
type: [chore]
area: [backend]

Resolved the #597 merge conflict in services/source_dna_registry.py: the
retired-master list keeps main's five title-stamped her-midnight-run and
city.pines masters ahead of this PR's six third-party-channel-mark entries
(1db4dbc0, 26625275, 27bd72d1, 29c71d49, 2b92acbe, 6e38aa63), and the
HELD_MASTER_SHAS block from #600 stays untouched. Normalized two blank-line
spacing slips in the PR's new test. No markers remain; 20 registry tests plus
four related suites (122 cases) pass.
