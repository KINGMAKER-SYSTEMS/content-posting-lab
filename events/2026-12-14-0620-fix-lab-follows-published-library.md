time: [06:20] [12-14-26]
agent: [claude]
worktree: [fix-lab-follows-published-library]
type: [fix]
area: [backend]

A registered source library with a backup master was always bound for its page,
even after the page had published a ShipStream library instead. Since 12-08
miles.of.memories77 publishes its ShipStream library while the Lab still
offered the old pool, so the Worker could not switch the page to a newer
import. The pool now wins only while the page's newest registered recipe names
it (or the page has no recipe). between.the.lines66, the other pool page, still
publishes its pool and is unchanged.
