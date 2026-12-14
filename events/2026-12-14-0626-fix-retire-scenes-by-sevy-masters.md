time: [06:26] [12-14-26]
agent: [claude]
worktree: [fix-retire-scenes-by-sevy-masters]
type: [fix]
area: [backend]

Every master cut from the "Scenes By Sevy" video (YouTube fKwwyst4e6M) is now in
RETIRED_MASTER_SHAS: 6e8db409 and 117775dd (snowedin.cozy), c883570f, 955966d5,
69cc956f and 3f40700c (pen.pal3). 7eaf07a4 was already there. Before this, the
Lab could still cut new clips for snowedin.cozy from 6e8db409. Both pages have
no source video until a new one is imported.

lola-veill's three masters (YouTube viLVqF3ytHM) and 3f40700c move from
HELD_MASTER_SHAS to RETIRED_MASTER_SHAS. They waited on the owner's crop
decision, and the answer is no cropping to hide a mark.

This only stops new cuts. No file, job record or other page's master changes.
