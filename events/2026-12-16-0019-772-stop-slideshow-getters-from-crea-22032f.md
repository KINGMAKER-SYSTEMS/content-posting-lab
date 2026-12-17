# Slideshow getters no longer create missing projects

- Time: 00:19
- Agent: ocean-api (AgentsWorld factory run, issue #772)
- Worktree: 772-22032f
- Type: fix
- Area: project_manager slideshow getters, app.py ProjectNotFound handler

Slideshow path getters create only the leaf directory inside an existing project root. A missing project raises `ProjectNotFound` (404 via app handler), so a stale project name no longer leaves an undeletable ghost project.
