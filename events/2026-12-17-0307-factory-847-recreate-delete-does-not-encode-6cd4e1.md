# Encode legacy recreate job ids on the delete path

- time: 03:07
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/847-6cd4e1
- type: bug fix
- area: frontend/src/pages/Recreate.tsx

`deletePastJob` interpolated the job id into the delete URL raw while the
project query was already `encodeURIComponent`'d, so a legacy id with a space
made `fetch` throw `TypeError` (Failed to parse URL) and one with `#` cut the
`project` query off as a fragment. The id is now encoded exactly like the
project. New tests in `Recreate.test.tsx` assert a past job id of `my job` or
`100%` issues DELETE on the encoded path and leaves the list when the response
is ok.
