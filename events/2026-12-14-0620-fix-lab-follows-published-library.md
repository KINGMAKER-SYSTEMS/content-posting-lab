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

Records carry no publish order of their own (dossierRevision goes down as well
as up), so the newest file time decides. When a record cannot be read, or the
times are missing, equal, in the future, or within ten minutes of each other
for different libraries (what a copy or a restore leaves), the binding stays as
it was and one warning is logged.
