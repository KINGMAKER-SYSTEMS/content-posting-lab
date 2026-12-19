time: [07:22] [12-14-26]
agent: [claude]
worktree: [fix-retire-cropped-marked-masters]
type: [fix]
area: [backend]

The last five held masters are retired: healing.in.the.hills 53baa32e, 9bae04e7,
d7a0a245 and 7511cfa8 (YouTube Owz-bv6s6oM) and izzyfliessolo 8752f50f (YouTube
a-8XiE7W7u4). They were held while the owner decided whether a crop that leaves
another channel's mark out of frame is enough. It is not: such footage is
avoided. HELD_MASTER_SHAS is now empty; holding a master still works the same.

The Lab already cut nothing from these five, so retiring them changes no page's output.

Twenty-two more masters are retired with them, from the other videos where another
channel's mark is in the picture: healing.in.the.hills 4, thingsleftunsaid52 2,
lovenightwalks 4, fog.line72 1, ellie.dayze 2, dashboardconfessions0 5,
friend.tech11 3, tinroof.lou 1. The Lab could still cut these, so a page with no
other master stops making clips until it gets a new video. Two of
healing's are short pool clips (1316ec4a, d9f9752e) whose place in Owz-bv6s6oM
is not known; the mark shows at all four places sampled in that video.
