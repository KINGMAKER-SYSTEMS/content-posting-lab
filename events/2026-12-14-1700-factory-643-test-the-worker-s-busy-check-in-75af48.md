time: [17:00] [12-14-26]
agent: [ocean-api]
worktree: [643-75af48]
type: [test]
area: [backend]

tests/test_local_worker.py: _FakeLabAndComfy now answers /queue only to GET (405
otherwise), serves a settable queue, and records every lab call with its
X-Worker-Key. New tests drive Worker.run_forever for one iteration: busy ComfyUI
gives one claim?busy=true check-in and no job claim; a free one gives one
long-poll claim. Mutating busy() to POST /queue now fails them.
