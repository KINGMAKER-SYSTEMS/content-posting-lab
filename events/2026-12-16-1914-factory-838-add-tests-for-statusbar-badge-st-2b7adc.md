time: [19:14] [12-16-26]
agent: [ocean-grok] [grok-4.7-build-fast]
worktree: factory/838-add-tests-for-statusbar-badge-st-2b7adc
type: [testing]
area: [frontend]

Added StatusBar.test.tsx so the bot badge, Clear button, Notion and email badges, sound plural with the completed-sound total, and the queue sum fail in tests if a ternary or a null guard is swapped. Each case renders StatusBar with a full props object.
________________________________________________________________________________
