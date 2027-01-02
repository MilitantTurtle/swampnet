# What's new

Swampnet shows this before you update. Older versions are described in the [commits](https://github.com/MilitantTurtle/swampnet/commits/main).

## 0.38.2

- When Antigravity stops because it isn't allowed to run a command, the page now says so, names the command, and lets you change what it may do. Before, the task kept looking busy
- When you then allow any command, an agent that was set aside over this starts again by itself

## 0.38.1

- An agent that picks up a task in a new conversation — a later task, or one a different model takes over — is now pointed to the project's HANDOVER.md again, not only on its very first task, so it doesn't start without the earlier context. A conversation it's resuming is unchanged

## 0.38.0

- Swampnet now asks whether Claude Code and Antigravity may run any command where they have no auto mode, such as Antigravity on Windows 10. It asks during setup, and above the tasks when such an agent is in your project. Until you choose, they only edit files there, as before
- An agent that makes images in Antigravity is told that a picture from the web, or one drawn with code, doesn't count

## 0.37.2

- An agent now gets what its earlier, finished tasks found, when a new task depends on them, so it doesn't start a follow-up having forgotten its own work
- When you change a task an agent wouldn't do, it now keeps the earlier reason, so the agent sees why you disagreed instead of starting blind

## 0.37.1

- An agent that is asked what a correction changes for other tasks keeps its full 15 minutes when you pause it. Before, the time ran out during the pause
- **Send now** says that a paused agent reads your message after you press Resume, also when it's waiting for work
- The page explains what a paused agent in its own app is doing, and when you have to stop it there too

## 0.37.0

- **Can also do** is filled in for Claude Code, Antigravity and Codex, as ticks that you can change
- The planners know which tool it is, such as Nano Banana for images in Antigravity, and the agent is told how to use it
- Antigravity can put its images into the project without needing permission for other commands
- Claude Code is no longer given web searches where it isn't allowed to do them

## 0.36.0

- Save points: the whole project is saved before and after each task, and when you press **Save now**. Go back to any of them with **Save points**, above the tasks
- Swampnet keeps them itself, or with Git in a hidden history. Your own Git repository isn't used or changed
- Saving is on for every project, and takes some room on your disk. Turn it off under **Save points** in a project's settings

## 0.35.0

- Update Swampnet from Settings > Updates. It shows what's new, and goes back to the old version if the new one doesn't start
- Swampnet can look for updates once a day. That's off until you turn it on

## 0.34.0

- Your messages go into a busy agent's own conversation, and you see when they were read
- One handover that only Swampnet writes. Text of your own in `HANDOVER.md` stays as it is
