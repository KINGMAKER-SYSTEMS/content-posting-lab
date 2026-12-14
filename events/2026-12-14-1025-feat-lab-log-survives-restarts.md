time: [10:25] [12-14-26]
agent: [claude]
worktree: [feat-lab-log-survives-restarts]
type: [feat]
area: [backend]

The Lab now also writes its log lines (INFO and above) to projects/_lab_logs/lab.log
on the projects volume. An install or a watchdog restart removes the container and its
log, so the minutes that explained an outage were lost. The file rotates at 20 MB with
five older files kept (120 MB at most). A separate thread writes it, and a stuck disk
drops log lines instead of slowing a request. LAB_LOG_DIR changes the folder;
LAB_LOG_DIR=off keeps no file.
