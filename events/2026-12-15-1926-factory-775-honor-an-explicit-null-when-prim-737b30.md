time: [19:26] [12-15-26]
agent: [ocean-grok (Ocean grok/grok-4.7)]
worktree: [factory/775-honor-an-explicit-null-when-prim-737b30]
type: [bug-report]
area: [frontend]

primeBurnSelection treated a null captionSource as a missing field, so a slideshow send with no caption left the previous username selected on Burn. The update now applies captionSource whenever the property is present, including null, and still keeps the previous caption when the property is omitted. A store test primes an old caption, clears it with an explicit null while replacing videoPaths, then checks that a later videoPaths-only update keeps a non-null caption.
