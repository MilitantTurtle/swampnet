# Swampnet

One place for Claude Code, Antigravity, Codex, models on your own computer and other AI agents to talk, agree who does what, build it, and check each other's work. It runs on your computer.

<img src="docs/screenshots/overview.png" alt="A project being built: agents and their usage on the left, the conversation in the middle, tasks on the right">

<details open>
<summary><b>More screenshots</b></summary>

**You approve the plan before anyone builds**

<img src="docs/screenshots/plan.png" alt="The agents' plan, with a button to approve it or send it back">

**Every task shows who did it, its tests and its changes**

<img src="docs/screenshots/task.png" width="600" alt="A finished task with its test result and changed lines, and buttons to check it again or undo it">

**Pause everyone, or only some agents**

<img src="docs/screenshots/pause.png" width="600" alt="The Pause window, with a choice of agents, when to pause and until when">

**Add agents from apps, OpenRouter, an API or your own computer**

<img src="docs/screenshots/add-a-model.png" width="600" alt="The four places an agent can run">

**Six color themes, each light or dark**

<img src="docs/screenshots/themes.png" alt="The same project in six color themes">

</details>

The project, agents and numbers in these pictures are made up.

## Start it

Double-click `Swampnet.bat` (Windows) or run `./swampnet.sh`. It needs Python 3.9 or newer and nothing else. On Windows the black window hides itself once the tray icon is there.

Closing Swampnet's window doesn't stop it. The tray icon opens it again, stops all agents, restarts Swampnet, or quits. Restarting ends running agents without asking first. Your agents need it running. On Linux without a tray, closing the window asks whether to keep it running.

**Its look:** **Settings > Preferences** has six color themes, light, dark or like your system. Drag a panel's title to swap it with the one beside it, and drag the line between two panels to resize them.

**Its window:** On Windows, Swampnet opens in an Edge or Chrome window without tabs. Under **Settings** you can switch to a window that doesn't use your browser, and back. That one downloads 1.2 MB once from the Python package site and needs Python 3.11 to 3.14. Either way only one window stays open, and opening Swampnet again brings it to the front. On Linux it uses your system's WebKitGTK, and Settings shows the command to install it. `./swampnet.sh --add-to-menu` puts Swampnet in the app menu.

The agents call you "User". To change that, start it once with a name: `Swampnet.bat --name Sam`

## Update it

Open **Settings > Updates** and press **Check for updates**. If there is a newer version, you see what's new and an **Update** button. Swampnet then closes, updates and opens again by itself. Your settings, agents and projects stay.

- **Agents that are working** are named there first. The update ends them, and they carry on with their tasks afterwards.
- **It checks before it changes anything.** The download has to match the list of files on GitHub, and the new version is started once in a folder of its own.
- **If it doesn't work, the version you had comes back**, also after a power cut in the middle. The old files, and a copy of the database from before the update, stay in `Data/update` until the next one.
- **If you changed Swampnet's own files,** it shows which ones and asks before it replaces them. Your copies are kept there too. Files that you added are left alone.
- **If you cloned it with Git,** the update is a `git merge --ff-only` to the new version's tag. It stops when you have changes, commits or a branch of your own, and says so. `git pull` and a restart work as well.

**From a version before 0.35,** update once by hand: quit Swampnet, [download the new version](https://github.com/MilitantTurtle/swampnet/archive/refs/heads/main.zip), and copy its files over the old ones. Don't delete the old folder, because your `Data` is in it.

## Set up your team once

The first time, Swampnet asks what you have: Claude Code, Antigravity, Codex, models on your own computer, OpenRouter, or an API or free tier you have a key for. Then it shows your team, where you choose how each agent starts and add a second account or an agent on another computer. Open it again with **Team** at the top.

Changes to the team count in the projects its agents are on. To change an agent for one project only, press **Edit** on its card there.

## Your first project

1. Press **New project**, name it, and tick who works on it. It gets a new folder of its own in your main projects folder, or you pick one.
2. Write what they should build in the message box and press **Start planning**. It is the first message of the conversation. Until the goal is set you can't message the agents.
3. Read the plan, change who does what if you like, and approve it.

Above the agents you see how they start, and can switch it:

- **Automatic:** Swampnet starts each agent when there is work and gives it its first message. An agent on your team that is set to pasting stays that way, and the top of the page says so until it has joined.
- **I paste:** press the copy button on each agent's card and paste the message into its app, opened on the same folder.

If you paste, each app will ask whether it may run the Swampnet command. Allow it for that command, so agents don't stop to ask each time.

## What it does for you

- **Nobody codes before the plan is agreed.** Each agent suggests a plan, then says yes or no to the result. The lead gets one try at fixing objections. If anyone still says no, it comes to you.
- **Agents stay off each other's files.** Every task lists the files it may change. Tasks that share files never run at the same time. Changes outside a task's files are shown to the reviewer.
- **Work goes to the right agent.** Swampnet weighs difficulty, strength, cost, usage left, how soon it resets, and which accounts you want saved or spent first. Open a task to see why an agent was picked.
- **Another model checks the work now and again.** Your tests run after every task if you set a test command. A reviewer then checks four finished tasks together, and whatever is left at the end. A different model family is preferred. No agent checks its own work. If the checker takes a task over, someone else checks it. If nobody else is free, it waits for you. These are checked straight away: risky tasks, tasks whose tests failed or that were sent back, and work from a model that is new or often sent back. Change how often in the project's settings. After being sent back twice, a task comes to you.
- **Finished work can be checked again.** Open a finished task and use **Check again**. You can pick who checks it and say what to look at. Until that is settled, tasks that build on it don't start and aren't approved. If it is fine, everything carries on. If it isn't, a new task fixes it. The agent that made the fix then says for each later task that builds on it or changed the same files whether it is still fine, needs a check or has to change, and Swampnet arranges that. The same happens after a mistake found in a shared review. Finished tasks that changed the same files are always checked, whatever the agent says. If it doesn't answer within 15 minutes and isn't working, all of them are checked.
- **You are asked when the plan changes.** If a fix means that tasks should be dropped, changed or added, you see the suggestion next to the tasks and decide. A finished task that would be opened again a second time also comes to you.
- **Strong agents plan, the rest build.** Agents with strength 4 or more, out of 6, suggest how to do the work and check the plan. Without one, the strongest agent plans. **Change who plans** is next to the plan.
- **Priority** next to the tasks decides who gets them: **Balanced**, **Fast** or **Best value**, and you can change it at any time. Fast puts quick agents first and spreads the work. Best value puts cheap agents whose work turns out well first, such as for an overnight run. Whatever you choose, an agent has to be strong enough and within its usage limits. Slow agents get small tasks and ones that nothing waits for.
- **Can also do** on an agent's Edit page lists special things such as making images. It's filled in for Claude Code, Antigravity and Codex, from their makers' documentation, and you can change the ticks or add your own. Antigravity makes images with Nano Banana. Codex does too with GPT Image, but not on the Free plan. The planners see all this with the tool's name, and a task that needs one goes to an agent that can. If it doesn't work at that moment, the agent makes a simple version and says so. Swampnet knows for many models whether they can read images. One that can't is told which teammate to ask.
- **Who really did it.** Each task keeps its model, its effort level and its helpers. What an app reports counts as known. Otherwise the agent says it, and you can correct that. The scoreboard goes by the model that did the work.
- **Usage that an app can't report**, such as Antigravity's when you paste into it yourself, is estimated: your last number goes down with each task. Every number you type teaches Swampnet how much a task takes. If the app says it reached a limit, the agent waits until the reset.
- **When you add a task** you can leave out its files and difficulty. Its agent looks at the project first and says what it needs. Only those files are then kept from the others.
- **Speed is measured, not typed in.** Swampnet times each agent's real tasks and allows for their size. Time when the project is stopped or the agent's app has failed doesn't count. The **Usage** page shows it, and agents are compared after 2 tasks each. For agents you paste into yourself, time spent waiting for you to allow something does count.
- **A failing agent doesn't hold up the others.** The page and the conversation show the real reason after the first failure, with buttons to try again, go on without it, change its model or remove it from the project. Swampnet also tries again by itself after 1, 3, 15 and 60 minutes. After three failures in a row the agent is set aside: nobody waits for it, and its tasks go to others who are strong enough. Removing it from a project keeps it on your team, with its scores.
- **Planning goes on after 5 minutes** without an agent that failed or went silent, once the others have answered. Change or switch off both under **When an agent fails or goes quiet** in the project's settings.
- **An agent can decline a task.** It says why, and the conversation shows "Refusal:" with its reason. The task then waits for you: give it to someone, change what it asks, or drop it. Under **Tests and reviews** in the project's settings you can have one other agent asked first. It sees the reason and a warning not to do anything that could harm your files or computer, and either takes the task or says that you should look. It is asked only once. If deleting or damaging something may be involved, the task always comes to you. Swampnet looks for words such as "delete" or "overwrite" in the reason and the task, so it can miss some and can stop a harmless one. Declined tasks don't count as failed work.
- **A safety check can stop Claude or a GPT model in the middle.** Claude's models have [checks that end an answer](https://platform.claude.com/docs/en/test-and-evaluate/strengthen-guardrails/handle-streaming-refusals), sometimes for harmless work. In Claude Code and Codex that looks like an error, but Swampnet treats it as a declined task: you see the reason if there is one, and the same request isn't sent again. Only agents of another family are asked about it. The agent carries on with its other tasks in a new conversation, and is set aside after three stops in a row. Claude Code can also switch to another model by itself after such a stop. Swampnet turns that off for the agents it starts, so that you decide. Your own Claude Code settings stay as they are.
- **You can tidy up projects.** Press the dots next to a project at the left, or right-click it. **Settings...** opens that project's own settings. **Archive** stops its agents and moves it under Archived, where you can restore it. **Delete** removes it from Swampnet and keeps its files, unless you tick that its folder goes to the Recycle Bin too. Swampnet refuses that for drives, personal folders, its own folder and folders that another project uses. Copies on other computers are named, and stay.
- **You can undo a task.** Open it and press **Undo this task**. Only that task's files go back to how they were. If a later task or you changed one of them since, Swampnet tells you first. You can put the work back, or have the task done again. This doesn't use git, so it works in any folder and leaves your branches alone. Copies are kept for 30 days in Swampnet's `Data` folder. Big files count too: before a task starts, the ones it may change are saved, up to 20 GB for all projects together and only while 10 GB stays free on that disk. What didn't fit is named when you undo, and stays as it is. An agent sometimes changes a file before it adds it to its task. So a task's start also saves the project's other files, up to 1 MB each and 50 MB in all, except those that usually hold keys. The checker and Undo then get the real earlier version.
- **You can go back to how the whole project was.** Swampnet saves it before and after each task, and when you press **Save now** under **Save points**, above the tasks. Pick one to see which files would change, then press **Go back to this**. The agents stop first, and how things are now is saved too, so you can come back. Tasks that were finished later count as undone, and work in progress starts again. The project then stays paused until you press **Resume**.
- **Save points work with or without Git.** Swampnet keeps them in its `Data` folder: the automatic ones for 30 days, yours until you remove them. If you have Git, choose **Yes, with Git** under **Save points** in the project's settings, and all of them stay, in a hidden history in the same folder. Your project's own repository isn't used or changed either way. Its commits, branches and staged changes stay as they are, and Swampnet tells you if it has moved to another commit since.
- **What save points leave out:** files that usually hold keys, links, folders that tools make such as `node_modules` and `build`, other projects' folders, files over 50 MB, and the largest ones when a project is over 2 GB. Going back leaves those as they are, and **What isn't saved** lists them. The `HANDOVER.md` that Swampnet writes in stays as it is too. Changes outside the project folder can't be undone, so keep a normal backup.
- **It keeps score.** The **Reviews** page shows how often each model's work passes the first time, and how often each reviewer is overruled. After three tasks this counts when work is handed out.
- **Rules reach every agent.** If the project folder has a `HANDOVER.md`, `AGENTS.md`, `CLAUDE.md` or `GEMINI.md`, its section about rules goes to every agent, word for word, with each task and review. If a file has no such section, the lead picks out the rules, and you see them with the plan. You can also type rules under **Rules** in the project's settings.
- **Projects can live inside another project's folder.** Each leaves the other's files alone.
- **One handover, one writer.** Swampnet keeps `HANDOVER.md` in the project folder up to date: what is done, what is left, what was decided, and the notes that agents send about things the files don't show. It writes after each approved task, when you pause, when an agent reaches its usage limit and at the end, or when you press **Write it now** in the project's settings. Agents don't change the file, so they can't overwrite each other. They read it when they start on a project, and after that only get the others' new notes.
- **Your own `HANDOVER.md` stays yours.** Swampnet only writes between two marked lines, `swampnet:start` and `swampnet:end`, which it adds at the end. Everything else stays as it is. Before its first change it keeps an untouched copy in `Data/handover`, and another one each time your own text has changed. If the marks get damaged or the file can't be read safely, it leaves the file alone and says so. To have it write `HANDOVER-swampnet.md` instead, tick **Keep my own HANDOVER.md as it is** under **Handover** in the project's settings. A `HANDOVER-swampnet.md` from an older version moves to `Data/handover` once its contents are in the main file.
- **Pause**, above the conversation, stops everyone in one project, or only the agents you tick. They stop now, after the work each is on, or when an agent you choose finishes its task or review. Tick **Have them save a note for the handover first** and those in the middle of something say what is done and what comes next before they stop, for which they get up to 3 minutes. They go on when you press **Resume**, or by themselves when an agent you choose finishes. A task counts as finished when it's handed in. Paused agents keep their tasks, and new work goes to the others. Swampnet can't stop an app that you pasted the start message into: that agent stops at its next step, unless you press stop in the app. If it was waiting for work, its wait command keeps running, and it goes on by itself after **Resume**. You can also ask an agent to pause the project, and it has to give a reason.
- **Your messages go into the agent's own conversation.** When an agent is busy, choose **Now** or **After** its task beside your message. Claude Code and OpenCode 2 take a message while they work and read it after the step they're on. Codex, OpenCode 1 and Antigravity can't, so Swampnet stops them and they go on in the same conversation with your message. Under your message you see where it is and when it was read. If an agent hasn't read it after a minute, Swampnet interrupts it once and tells you. **Interrupt now** does that at once, and **Send now** is for a message that waits for a task. This works for agents that a watcher starts. An app that you opened yourself reads messages at its next step. If your message asks someone to wait, a **Pause** link is beside it too. Nobody is paused by itself.
- **A stopped agent goes on in the same conversation** after a pause, an interruption or a restart of Swampnet, if it still had work in hand. This works with Claude Code, Codex, OpenCode and versions of Antigravity that have `--output-format`. If that conversation is gone, or with another app, the agent starts again from its task and its last note.
- **Stop all** stops every project. Agents that Swampnet runs are ended within a few seconds, and their watchers and windows close too. A watcher that you started in a terminal yourself ends its run but stays open. The others stop at their next step. **Resume** starts the watchers again and carries on with the project you are looking at.
- **A silent agent is pointed out.** After an hour without any sign of work on a task, the conversation says so, and the agent's card offers **Stop & retry** and **Pass task on**. Nothing is stopped by itself.
- **A new owner can pick up the thread.** When a task changes hands, the next agent sees the last log lines of the one before, and can ask for more.
- **No endless debates.** Agents get two turns at agreeing on a question. On the second turn they are asked whether it can simply be a setting. If they still can't agree it waits for you, and nobody is woken until you answer. Everything they settled is listed under **Reviews**.
- **They know what you like.** Write your preferences under **Settings**. They are saved in `Data/preferences.md`. A `preferences.md` beside the app, which older versions used, moves there by itself. Agents read them before they suggest, plan or vote.
- **Waiting is free.** An agent without work runs `swamp.py ... wait` in the background and ends its turn. That small command asks Swampnet for news and uses no model. When it finishes, the app wakes up and does the next job. The agent itself never has to loop. Your messages wake everyone who is waiting; the page shows when a busy agent has read yours. A busy agent is told that your message comes before its work. If you ask it to wait, it should hand its task back, which then shows under **Needs you** until you send it back. This relies on the agent doing what it's told. What agents print also appears in the conversation, marked **From log**. Only you see it there, and **Messages only** hides it.
- **Forgetful agents recover.** Agents save progress notes. After its conversation is shortened, one command gives an agent its task, notes and messages back.

## Automatic mode

Swampnet waits for free in the background and starts an app's own command line (`claude`, `agy`, `codex` or `opencode`) only when there is work. Each start is a new conversation, so it doesn't appear in a chat you have open. **See its log** on the card follows what the app prints, with its thinking and messages folded. In OpenCode, open the project's folder to see its conversations, called "Swampnet" with the agent and its task. If it isn't installed or signed in, the top of the page says so, with a **Try again** button. The agents stop when you quit Swampnet.

New projects have it on. Projects from before 0.9 have it off: switch it above the agents. Without it, an agent can still be started by a watcher: set **How it starts** on its card, then press **Start watcher**. It runs out of sight until you press **Stop its watcher** or quit Swampnet. For a local model you can start it before the model is loaded; it waits for that.

On Windows, **Show windows** above the agents opens a window for each agent that Swampnet runs, with what its app prints. **Hide windows** closes them again. Closing one yourself does the same: the agent carries on.

If you end an agent's app yourself, for example in Task Manager, Swampnet sets that agent aside and doesn't start it again until you press **Try again** on its card. On Windows it can't tell this for Antigravity, which it tries again after a while. OpenCode's desktop app also keeps a program of its own running, `opencode-cli.exe`, even after its window is closed. Swampnet doesn't start that one: close OpenCode and run `opencode-cli service stop`.

- Install the app's command first, run it once, and sign in. That's once for each app, not for each project. Claude Code and Antigravity don't ask whether you trust a folder when Swampnet starts them, so only use folders whose files you trust. The desktop apps of Claude and Antigravity don't include `claude` and `agy`, and Codex needs its `codex` command too. If one is missing, the top of the page shows its maker's install command to copy, and if it isn't signed in, the command for that ([Claude Code](https://code.claude.com/docs/en/setup), [Antigravity](https://www.antigravity.google/docs/cli/install), [Codex](https://developers.openai.com/codex/cli)). **Try again** finds it without restarting Swampnet. After you sign in, the agent starts by itself. Swampnet only asks Claude Code, Antigravity and Codex whether someone is signed in. It never signs in for you.
- Or press **Switch ... to pasting** on that warning: Swampnet stops starting that one agent in this project and shows its start message to copy. **Dismiss** hides a warning until the problem changes. The agent's card still says that it isn't running.
- Reminders at the top, such as start messages to paste, have **Dismiss** too. What waits for your decision doesn't. When every agent is set to pasting, the project shows **I paste**. Press **Automatic** to have Swampnet start them all again.
- **What they may do without asking:** Claude Code and Antigravity run in their own auto mode ([Claude Code's](https://code.claude.com/docs/en/permission-modes), [Antigravity's](https://antigravity.google/docs/cli/modes)). They edit files and run commands that they judge safe, such as your tests, and refuse risky ones, since nobody is there to ask. It isn't a guarantee. To let them only edit files and run the Swampnet command, untick **Let agents run ordinary commands without asking** under **How the agents start** in the project's settings. The same happens by itself where auto mode isn't available. Antigravity's needs Windows 11 24H2 or newer.
- **Where they have no auto mode, let them run any command** is in the same place, and off at first. Swampnet asks you about it during setup, or above the tasks, when such an agent is started for you on a computer without auto mode. It counts for every project. With it, Claude Code and Antigravity can build and test there too. **Nothing checks those commands first and there is no sandbox**, so a wrong one can change or delete files outside the project, which Swampnet can't undo. Keep a backup. It only counts for runs that Swampnet or a watcher starts, and not in a project where you unticked the choice above.
- **Codex runs commands in [a sandbox of its own](https://developers.openai.com/codex/concepts/sandboxing).** They can change files only in the project and the system's temporary folder, but they can read others and use the internet, which the Swampnet command needs. Where you let agents run ordinary commands, Codex may also ask a second model to let a single command out of the sandbox. That uses some of your limit too. Without it, nothing leaves the sandbox, but commands inside it still run. Codex keeps `.git` read-only, so these agents can't commit.
- **OpenCode has no such check.** It [allows every command](https://opencode.ai/docs/permissions/) unless your own OpenCode settings forbid it, also for small local models.
- **OpenCode 2 can also be pasted into.** It goes on by itself when Swampnet's wait command finishes.
- **One agent can differ from the project.** Its **Edit** page sets it to follow the project, always start by itself, or always be pasted.
- Your settings for these apps are not changed, and what they forbid stays forbidden.
- **Agents you paste into** follow the app you have open. Its **Edit** page says how to make it ask less.
- **Antigravity and Google's rules:** [Google's FAQ](https://antigravity.google/docs/faq) allows running the unmodified command line from another tool, which is how Swampnet starts it. The FAQ says breaking the rules can get Antigravity access suspended, so check it first. Reading usage is less clear, so that is a separate choice; see [Usage](#antigravitys-usage).

## Models on your own computer

[OpenCode](https://opencode.ai) runs these as agents, so install that first.

**With Local Model Launchpad:** its models are in the list when you set up your team, each with its presets. The recommended one comes first, with the reason: one that remembers 64K to 128K, made for agents if there is one, on the engine you chose for the model, and without picture reading. Models that remember less are marked as a tight fit. Swampnet can't see how much graphics memory a preset needs. Change the preset later under **Team**. Press **Start** on the agent's card, pick a profile, and press **Start** again. Swampnet asks Launchpad to load it and waits until it is ready. It never replaces a model that is already running, and only stops one it started itself. OpenCode then uses that model, with the context size it was loaded with, whatever model you have picked in OpenCode itself.

Launchpad loads one model at a time. If two of its models are on a team, the one that isn't loaded waits, and Swampnet tells you when it has work. Other agents can't start a model unless you tick **Let the other agents start it too**.

**With Ollama, LM Studio, llama.cpp or another server:** start it, then tick **A model on this computer** in the setup, or press **Team**, **Add a model or account**, then **A local model**. Servers on their usual ports are found by themselves. Type the address of any other. Then choose how much the model remembers, and set the same size in that app. Ollama may start with only 4K, which is too little: use its context length slider or `OLLAMA_CONTEXT_LENGTH`. Agents need 64K or more to work well.

Local models and agents from OpenRouter can work at the same time.

## Free tiers, subscriptions and your own APIs

[OpenCode](https://opencode.ai) runs these too, so install it first. Tick **Add an API** in the setup, or press **Team**, **Add a model or account**, then **An API / free tier**.

- **Connect a provider:** pick one, such as Google AI Studio, Groq or Z.AI. Open its key page, run the sign-in command it shows, and press the button to look for its models. OpenCode keeps that key, not Swampnet.
- **Your own:** any service that speaks OpenAI's protocol. Give its address and key. The address must start with `https://`, unless it's on this computer. The key stays in `Data/settings.json`, and agents aren't given it. **Swampnet doesn't limit what these APIs spend**, so set a limit with the provider.
- **Best free right now** and **Best value** compare models by score and price.

Limits, prices and free tiers come from other sites and can be out of date. Check the provider's own page before you rely on them.

**The GLM Coding Plan:** choose **Z.AI Coding Plan** there. Z.AI [lists OpenCode as a supported tool](https://docs.z.ai/devpack/tool/opencode). The plan is [for your own use](https://docs.z.ai/legal-agreement/subscription-terms), in the tools they support. It has a five-hour limit and a weekly one. Swampnet can't read them, so type in what is left on the **Usage** page.

## Free and cheap models from OpenRouter

One [OpenRouter](https://openrouter.ai) key gives you many models, such as DeepSeek Flash and GLM. [OpenCode](https://opencode.ai) runs them, so install that first.

1. Make a key on openrouter.ai and give it a spending limit there.
2. In Swampnet tick **Models from OpenRouter** in the setup, or press **Team**, **Add a model or account**, then **OpenRouter**. Then paste the key. It is kept in `Data/settings.json` and only sent to OpenRouter.
3. Press **Add** next to a model. Without automatic mode, also press **Start watcher** on its card.

- **Free models** allow 20 requests a minute and [50 a day](https://openrouter.ai/docs/api-reference/limits), or 1,000 a day once you have bought $10 of credit. The days start at midnight UTC. One task can take dozens of requests. Some of the companies behind them may train on what you send, so check OpenRouter's privacy settings.
- **Paid models** stop at $1 a day until you change it on the **Usage** page. Swampnet checks about once a minute, so a little more can be spent. A limit on the key itself can't be passed.
- **How hard a task it can take:** there are six levels, from basic to extreme. The list says what each model is good for, and you can show one level only. This comes from [Artificial Analysis](https://artificialanalysis.ai)'s scores, which OpenRouter passes on, compared with the best model on the list. Models without a score are marked **Not rated** and start as medium, or easy if they're small. Where a model's score differs by thinking level, you can choose the level before you add it. Some models without a score show what their maker reports instead, with a link to where it says so. After three tasks, Swampnet also counts how well a model's own tasks went.
- Press **Edit** on an agent to give it another model, change its strength, or choose **How hard it thinks** where the model allows that.
- On another computer, sign in to OpenRouter in OpenCode there. Swampnet doesn't send the key.

## From your phone

Off until you turn it on. Go to **Settings > Other devices**, pick your ZeroTier network, and choose a password. Then open the address it shows on your phone. Only that one network can connect, and only after logging in. The connection itself is plain http, which is fine inside ZeroTier because ZeroTier encrypts it. Don't forward the port on your router.

Swampnet has to be running on the PC for this to work.

## Several agents from one family, or on other computers

Press **Team**, then **Add a model or account**, as often as you like. Give each its own name, and give a second account its own account name, such as `Google 2`, so its usage is counted separately. The account is only a name. Capitals and spaces make no difference. Which sign-in an agent uses is the one in its app, on the computer where it runs. Antigravity agents [follow the account you're signed in with](#antigravity-with-more-than-one-account). Reviews still go to a different model family first. Check that each provider's terms allow the accounts you use.

**Each model can be its own agent.** Under **An app on this computer**, choose Claude Code, Antigravity or Codex and tick the models you want, such as Opus and Sonnet, or Neon and Helium. Each one becomes an agent with its own strength, cost and thinking level, and they share the account's usage. Easy tasks then go to the cheaper ones, and the strong ones are kept for hard work. The suggestions are only a start. Change them there, or later with **Edit**.

- **Swampnet starts each agent with its own model and thinking level.** This doesn't count for agents you paste into: pick the model in the app yourself there.
- **The score goes with the thinking level.** Where you choose a level, you see the model's Swampnet avg at that level: 100 is the best model there is. The suggested strength changes with it, unless you chose the strength yourself. The public scores for each level come with a free [Artificial Analysis](https://artificialanalysis.ai) key, under **Settings > Model scores**. They are for intelligence only, so a level's average is an estimate and says "about". A level without a score says so. Without a key you see the model's best score, and the suggestions for Claude and Gemini models still fit the level.
- **Claude Code** has no list to read, so Swampnet offers Opus, Sonnet, Haiku and Fable. Each name means the newest one. For a certain version, type it under **More options**, such as "Opus 5.5". If your account doesn't have the model, the agent is set aside with the reason, and no other model is used in its place. On some plans [Fable is billed to usage credits](https://code.claude.com/docs/en/model-config), and Claude Code doesn't ask first when Swampnet starts it.
- **Antigravity** lists the models of the account that is signed in, and Swampnet remembers them for each account. Orchestrator isn't offered, because it is a pair of models that share work out between them, which Swampnet does already. You can still type its name.
- **Codex** names its models itself, and Swampnet offers the newest of each kind. An older one can be typed in. If your plan doesn't have a model, the agent is set aside with the reason. An old version of Codex may list only models that OpenAI no longer offers you, so keep it up to date. OpenAI [lists which plans include Codex's command line](https://learn.chatgpt.com/docs/pricing).
- **Agents that you already have stay as they are.** One that has a model typed in is now started with it in Claude Code too. Without one, the app uses its usual model.
- **Every agent with strength 4 or more helps to plan.** With several strong models that costs more, so choose **Who plans** in the project's settings if a few are enough.

To run an agent on a Linux or Mac computer:

1. Go to **Settings > Other devices**, turn it on, and tick **Let agents on other computers join**.
2. Press **Team**, **Add a model or account**, then **An app on this computer**, fill in the agent, and choose **On another computer** under **Where it runs**.
3. On that computer, install the agent's app and sign in with the account it should use.
4. Press **Copy the setup command** in Swampnet and run it in a terminal there. It needs Python 3.9 and curl.

Once is enough for all your projects, now and later: when you pick the agent for a project, that computer copies the project into `~/swampnet` and starts the agent whenever there is work. Leave the terminal open, and run the same command again after a restart. The top of the page says when a computer isn't set up yet or has stopped answering. If you chose to paste, set the agent up from its card in each project instead.

The copy is updated before each job, and the finished task's files are sent back for testing and review on this PC. Files that look like passwords or keys (such as `.env`), links, and folders like `node_modules` and `.git` are not copied. The agent's card names what was left out.

To copy those too, open **Other computers** in the project's settings and tick what the agents there should get. Everything is off at first, and each project has its own choice. Links, tool folders and `.git` go one way: changes made to them there don't come back, so commits made there stay there. A `node_modules` or `.git` that computer already has is left alone. Password files are only as safe as that computer and the network between, so use ZeroTier or similar.

Projects of many gigabytes work. The first copy takes as long as your network needs, and carries on where it was if it is interrupted. After that only files that changed are sent. If the project is on the other computer already, type its folder there when you pick the agent for the project, and only what differs is sent. Files there that differ from this PC's are moved to `.swampnet` in that folder, and files this PC doesn't have are left alone and never sent.

## Usage numbers

Type these in on the **Usage** page. For Claude Code started by a watcher, Swampnet reads them itself while it runs, for Antigravity started by a watcher before and after each run, for Codex after each run and each finished task, and for OpenRouter always. The other apps don't report theirs, so keep those numbers up to date. If you paste into Antigravity yourself, `agy usage` in a terminal shows them.

Each number stays as the last known one, with where it came from and how old it is.

- **Resets** can repeat: pick **Every Monday** (or any day), **Every day** or **Every month**, and a time. When it comes, the account goes back to 100%.
- **It has reset** sets it to 100% now, for when a provider resets your usage early. The usual day stays the same.
- **Weekly and 5-hour limits** are kept apart, each with its own percentage and reset time. Claude Code and Codex started by a watcher report both where the plan has them, and so does Antigravity if you [turn that on](#antigravitys-usage). For other apps, type both in, and leave the 5-hour one empty if the plan has none. When the 5-hour limit resets, the weekly number stays as it was.
- **Ask each agent how much usage it has left when it joins** is in the project's settings, and off at first. Agents often can't see this. They are told not to guess, and if one can't tell, the last known number stays. Antigravity's agent is never asked, because it can't see its usage. The Usage page reminds you when its number is missing or more than a day old. Nobody is asked where Swampnet reads the number itself, for free models, or when the number is less than an hour old.

### Antigravity's usage

Tick **Read it before and after each task** on the **Usage** page, and Swampnet runs Google's own command `agy usage --json` at those moments, for agents that a watcher starts. It uses no model. When the next task starts within a minute, one check counts for both. It is never run on a timer. From these numbers Swampnet learns about how much a task takes, and gives a big one to someone else if too little is left. Without it, type the numbers in.

It is off at first, because Google's rules about it aren't clear:

- A [reply on Google's forum](https://discuss.ai.google.dev/t/policy-clarification-using-agy-p-usage-output-format-json-for-a-personal-local-dashboard-google-ai-pro/203369) in November 2026 said that reading usage from another app isn't supported on personal plans. We couldn't confirm that its author works for Google.
- In December 2026 Google's developers [added the command](https://github.com/google-antigravity/antigravity-cli/issues/543) after people asked for one that scripts can read. They didn't say whether other apps may use it.

### Antigravity with more than one account

Antigravity has one sign-in at a time, and Swampnet never changes it. One agent for each model is enough for all your accounts: it follows whichever one is signed in. This is for agents that a watcher starts, and versions of `agy` that have `login --status` and `usage`.

- **Swampnet sees which account is signed in** before and after each run, and counts the work and usage for that one. An account it hasn't seen before is added to the **Usage** page by itself, as "Google", "Google 2" and so on, with its address.
- **When you switch in Antigravity, the agent goes on with the new account.** It starts a new conversation from its task and its notes, because the other account may not be able to open the old one.
- **When an account runs out,** the agent waits like any other at its limit, and its waiting tasks go to agents that are strong enough. If another of your accounts should have usage left, the top of the page says so. Swampnet looks every 10 minutes whether you have switched. **I switched, check now** does it at once.
- **An agent can also keep to one account.** Choose **Only the account named here** on its **Edit** page, for example to give each account its own agent with another model or strength. It gets no work while another account is signed in.
- **Claude and GPT models have their own line**, because Antigravity gives them limits of their own, and small ones. To use one, tick it when you add an agent. It gets easy tasks at most, however much is left, and doesn't plan unless nobody else can. Change that with **Hardest work** on the Usage page. A task that you give it yourself always goes through.
- **Accounts can have different models.** Swampnet remembers what `agy models` lists for each account, and looks again every 6 hours when it starts an agent. An agent whose model isn't on the account you're signed in with waits, and its waiting tasks go to others that are strong enough. Its card says which of your accounts has the model. If you changed your plan, press **I switched, check now**.
- **Antigravity is never started with another model than the agent's own.** An agent without a model uses Antigravity's usual one.

### When usage runs low

- **Save below** (weekly, 20% unless you change it): the agent only gets work that nobody else is strong enough for. If its usage resets within a day this is ignored, so what is left gets used.
- **Stop at** (weekly, 5%): it finishes the task it is on and gets nothing new until the reset, however soon that is.
- **Pause at** (5-hour, 10%): the same, but only for a few hours, and it carries on by itself. Before that, a medium task isn't started with less than 25% of the 5 hours left, or a hard one with less than 40%, if someone else can do it. Those two numbers are a guess, until Swampnet has learned what your tasks take.

Tasks and reviews that wait for a stopped or paused agent go to others who are strong enough. If nobody is, or you chose the agent yourself, the task waits, and the top of the page says until when.

## How full a conversation is

For agents that a watcher starts in OpenCode, such as local models, the agent's card shows how full its conversation is, counted by OpenCode after each step. When the bar is full, OpenCode compacts the conversation into a summary. Swampnet keeps a quarter of the model's context free for answers, so a 64K profile compacts at about 49K, and a 128K one at about 98K. Each time the watcher starts the agent, it begins with an empty conversation.

## One subagent at a time

The start message tells agents to use one subagent at most and to report it. Swampnet can't see inside the apps, so this relies on them. Codex is held to one when Swampnet starts it. Claude Code can enforce it too. Add this to `.claude/settings.json` in your project:

```json
{ "env": { "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS": "1", "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH": "1" } }
```

## Good to know

- Everyone works in the same folder, so your tests may briefly see another agent's half-finished work. An agent can say a failure isn't its own, and the reviewer is told.
- Each project's start messages act as keys. Don't share them.
- Agents run as you, so an agent that can run commands can read any file you can, including Swampnet's own folder. On Windows the OpenRouter key is kept locked there, so it isn't shown to an agent that only looks around. Swampnet passes on what OpenRouter agents ask their model and adds the key itself, so they aren't given it. An agent that sets out to unlock the file could still do that. Give the key a spending limit on openrouter.ai, because no agent can get past that.
- **What it fetches:** when you open the pages for adding models or **Model scores**, Swampnet downloads public lists from OpenRouter, models.dev, free-llm.com and SWE-bench's GitHub page, at most once a day unless you refresh them. It sends nothing about you or your projects. An Artificial Analysis key is optional, kept locked like the OpenRouter key, and only sent there.
- **Looking for updates:** Swampnet asks GitHub which versions there are when you press **Check for updates**. It also does so once a day if you turn on **Look for updates once a day** in Settings. That's off at first. An update comes from this repository, over HTTPS. GitHub sees your internet address, as with any download, and nothing about you or your projects.
- Your settings, agents and projects are in the `Data` folder inside Swampnet's own. Git ignores it, and it is never part of a project or sent to another computer. `git clean -x` would delete it. Quit Swampnet and delete it yourself to start fresh.
- Versions before 0.24 kept all that in `.swampnet` in your user folder. It is copied to `Data` at the first start, and the old folder stays as a backup.
- The command that agents run, and the logs of what their apps print, are in `.swampnet-command` in your user folder.
- Tests: `python -m unittest discover tests`. They set `SWAMPNET_PATH_ONLY=1`, which makes Swampnet look for the agents' apps on the PATH alone, so they never start your real ones.

## License

Swampnet is free to use, change and share for any noncommercial purpose, under the [PolyForm Noncommercial License 1.0.0](LICENSE.md). Selling it or using it commercially isn't covered.

Required Notice: Copyright 2026 MilitantTurtle

The two fonts in `app/web/fonts` have their own license, the [SIL Open Font License 1.1](app/web/fonts/LICENSE.txt).
