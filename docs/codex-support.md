# Codex support

## Supported surfaces

Codex CLI finds each deployed public skill through its generated adapter under `~/.agents/skills/<name>`, which points to the authoritative skill under `~/.claude/skills/<name>`, since Codex reads personal skills from `~/.agents/skills` ([Agent Skills](https://learn.chatgpt.com/docs/build-skills)). The adapter carries the skill's description, a user-only skill's included, and, for a user-only skill, an `agents/openai.yaml` that turns off implicit invocation. Start a skill explicitly with `$<skill>`, or let Codex choose it. By default Codex offers a skill to the model by its name and location only, leaving its description out, so the model chooses it when its name matches the task; the `omit_skill_descriptions = false` setting under `[features]` in `config.toml` turns descriptions back on ([Agent Skills](https://learn.chatgpt.com/docs/build-skills)). Name the skill in your request when you want it to run. See [Skills](skills.md) for each skill's arguments.

## Checking discovery

After deploying, check that Codex finds every adapter without starting a model:

```bash
python deploy.py verify
```

Codex detects newly deployed and updated skills on its own, but a Codex session already open when you deployed may not show one that `verify` found; restart it then ([Agent Skills](https://learn.chatgpt.com/docs/build-skills)).

Codex CLI has no command that lists skills, so the verifier starts `codex app-server` from an empty directory and sends it a `skills/list` request, which the [app server reference](https://learn.chatgpt.com/docs/app-server) documents. The app server answers without a sign-in and lists every copy of each skill it finds, user-only skills included, and each skill file it could not load, with its reason. Codex marks `codex app-server` experimental, a command that may change without notice ([command reference](https://learn.chatgpt.com/docs/cli/reference)), so a Codex release may change that answer; the weekly run of the [`deployable` workflow](../.github/workflows/deployable.yml) on the latest Codex is what notices. An adapter Codex found but could not load is `NOT FOUND` with Codex's reason, such as ``could not load it: missing field `description` ``. An adapter is `FOUND` when Codex lists it, enabled, and lists no other enabled skill of the same name. A same-named skill elsewhere, such as under `~/.codex/skills`, is reported as `SHADOWED`, because Codex offers both and does not merge them ([Agent Skills](https://learn.chatgpt.com/docs/build-skills)). Codex CLI before 0.88.0 does not say whether a skill is enabled, so the verifier reports an older one as `OUTDATED` without starting it. A Codex CLI whose version it cannot read, because `codex --version` fails, prints no version, or cannot start, it reports as `UNUSABLE`, naming what that probe did, and lists none of its skills, so the runtime fails verification. The same command checks Copilot CLI when it is installed.

On Windows, Codex looks for personal skills in your Windows profile folder, whatever `HOME` or `USERPROFILE` says. The deployer therefore installs into the profile folder that `USERPROFILE` names even when `HOME` points somewhere else, as it does by default in MSYS2. A deployment, a dry run included, and `python deploy.py check` name that folder on their `Home:` line and warn when `HOME` differs. If `USERPROFILE` itself has been changed, the adapters land where Codex never looks, and the verifier reports them as `NOT FOUND`. A `USERPROFILE` that is not an absolute path is refused by name by every command of `deploy.py` once its command line is read, before anything else, as `HOME` is on Linux and macOS, rather than completed from the working directory.

On Linux and macOS, Codex looks for personal skills under `HOME` ([Agent Skills](https://learn.chatgpt.com/docs/build-skills)), where the deployer installs, so the same check, run as `python3 deploy.py verify`, reads the same adapters; the [`deployable` workflow](../.github/workflows/deployable.yml) runs it on fresh Ubuntu and macOS runners as it does on a fresh Windows one.

`codex debug prompt-input` also lists skills, but only those the model may choose for itself, so it leaves out user-only skills such as `update-coding-agent-skills`, whose adapter's `agents/openai.yaml` asks Codex never to offer them to the model. The verifier reads it on every run, without a sign-in or a model, and reports a user-only adapter it lists as `EXPOSED`, which fails the check. The skills Codex offers the model share a budget: the initial skills list takes at most 2% of the model's context window, or 8,000 characters when Codex does not know the window ([Agent Skills](https://learn.chatgpt.com/docs/build-skills)), and the `skills.max_context_tokens` setting in Codex's `config.toml` sets it in tokens instead, up to the cap that the `skills.max_context_tokens` entry of the [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference) gives. Over it, Codex shortens the descriptions first, when they are turned on, and then leaves skills out of the model's catalog, though it still lists them ([Agent Skills](https://learn.chatgpt.com/docs/build-skills)), so an adapter the model may start that the catalog leaves out is `OMITTED`, which fails the check too, since the model cannot choose it. Fewer skills, or a larger `skills.max_context_tokens` while it is below that cap, brings it back; at the cap, only fewer skills do. When this second probe fails after the listing answered, or prints no skills list it can read, the verifier says so, as `Listed its skills, but cannot read which ones it offers the model (codex debug prompt-input): <reason>`, and fails Codex, since it cannot tell whether a user-only adapter is exposed or another one omitted; a failed listing is `Cannot list its skills: <reason>`, `its skills/list answer was refused: <reason>` among them when Codex answered with JSON the verifier does not read, and the catalog is then not read. An adapter's `agents/openai.yaml` the verifier cannot stat fails Codex the same way, as `Listed its skills, but cannot read which adapters only the user starts, from their agents/openai.yaml: <path>: <reason>`, rather than passing the adapter as one the model may start.

## Running skill scripts

The skills' scripts run in Codex's sandbox. On Windows, Codex CLI cannot run them until that machine has the settings "[Windows sandbox mode](#windows-sandbox-mode)" and "[Python app execution aliases](#python-app-execution-aliases)" give, which Linux and macOS have no use for. On every platform a skill that reaches the network needs the [network access](#network-access) setting, and one that keeps a store in your home folder or changes a repository's `.git` needs that [write allowed](#writing-outside-the-workspace). On Linux and macOS the skills' commands name Python `python3`, as Linux distributions and macOS installs do. Codex's sandbox on Linux and WSL2 is bubblewrap, which [On Linux](installation.md#on-linux) installs, with the AppArmor note [Codex's sandboxing guide](https://learn.chatgpt.com/docs/sandboxing) gives for Ubuntu releases that restrict user namespaces; on macOS it is the system's Seatbelt, which needs no setup. The runtime canary has run the skills in Codex on macOS and on Linux in WSL2 Ubuntu, so a script Codex refuses there is worth reporting. Claude Code and Copilot CLI need none of these settings, though on Linux their own sandboxes, when on, need bubblewrap too ([On Linux](installation.md#on-linux)). The Codex desktop app sets up its own sandbox, which the CLI does not inherit, so a skill that works in the app can still fail in `codex` or `codex exec`.

## Windows sandbox mode

`codex exec` runs in a read-only sandbox by default, and `--sandbox workspace-write` lets it edit ([non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode)). On Windows, without a Windows sandbox setting in `~/.codex/config.toml`, the runtime canary found it still read-only under `--sandbox workspace-write`. With approvals turned off, which is how the canary runs `codex exec`, Codex then refuses every shell command, even a `Get-Content` of the skill file, with a message such as:

```text
exec_command failed: CreateProcess ... Rejected(...) blocked by policy
```

Codex's Windows sandbox has the implementations that OpenAI's [Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox) page describes. Set the first one your machine allows:

- **MXC** is the one OpenAI recommends on compatible Windows devices. It uses Windows' own process isolation and needs no administrator-approved setup, no extra Windows accounts, and no firewall rules, but it needs a Windows 11 build recent enough, and capabilities Microsoft is still rolling out, as that page lists. `prefer_mxc` uses it where the device offers it, and the `[windows] sandbox` value below where it does not; `sandbox = "mxc"` instead fails where MXC is unavailable.
- **Elevated** is OpenAI's fallback. It runs commands as dedicated lower-privilege Windows users, which a one-time setup creates with an administrator's approval ([Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox)): Codex asks for it, through a Windows administrator prompt, the first time it needs the sandbox. If that prompt was dismissed, type `/setup-default-sandbox` in Codex to run the setup later: the command appears on Windows while Codex is using the degraded sandbox, and it follows the same administrator setup ([developer commands](https://learn.chatgpt.com/docs/developer-commands?surface=cli)). The setup is per machine: the credentials it stores are bound to the machine, so a `~/.codex` folder copied from another one needs it again, as [Setting up a machine](setting-up-a-machine.md) shows. On a managed machine where you are not an administrator, IT runs that setup for your account with `codex sandbox setup --elevated --user '<domain>\<user>' --codex-home '<your .codex folder>'`, which also saves the setting.
- **Unelevated** is a weaker legacy fallback, for a machine whose policy allows neither of the others.

To try an implementation before you save it, name it for one command, here MXC, which prints `MXC_OK` where the device supports it ([Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox)):

```powershell
codex -c windows.sandbox=mxc sandbox --include-managed-config --permission-profile :workspace -- cmd.exe /d /c echo MXC_OK
```

For MXC with the elevated fallback, add this to `~/.codex/config.toml`:

```toml
[features]
prefer_mxc = true
[windows]
sandbox = "elevated"
```

Confirm that the sandbox starts a command, without starting a model, from any folder:

```powershell
codex sandbox --include-managed-config --permission-profile :workspace -- python -c "print(42)"
```

It prints `42`. A failure names the implementation that could not start, such as `MXC launcher: failed to create the process security environment`, so set the next one; `The file cannot be accessed by the system` means `python` is an app execution alias (below). The first run of the elevated sandbox may ask for the administrator's approval of its setup.

`python deploy.py check` reports the mode Codex would use, without calling a model, whenever Codex CLI is installed on Windows and meets its version floor. Its `codex sandbox` line is `FOUND` with `workspace-write` when the setting is read, and `UNUSABLE` while it is missing, naming the mode Codex would use instead, usually `read-only`, the two settings the TOML above sets, and this section. It reads the mode from `codex --sandbox workspace-write debug prompt-input`, which prints the instructions Codex would send ([command reference](https://learn.chatgpt.com/docs/cli/reference)), including a line saying which `sandbox_mode` is in effect. When that command cannot start, fails, or names no mode, the line is `UNUSABLE` too, and gives the reason and the command to run by hand in place of the settings. It reports the configured mode only: it does not run the command above, because a first run of the elevated sandbox asks for an administrator's approval, which a check must not do, so a `FOUND` line still leaves that command to confirm that the sandbox starts.

The [runtime canary](../tools/runtime_canary.py) starts Codex with `--ignore-user-config`, so it does not read this setting. It passes the value on the command line instead, as `-c windows.sandbox=elevated`, and prints it as `SUPPLIED codex "windows.sandbox=elevated"`. Codex has deprecated `-c` and `--config`, keeping them for its legacy configuration keys and pointing to a dedicated flag or `config.toml` for the rest ([releases](https://github.com/openai/codex/releases)). `windows.sandbox` has no flag, so it stays a `-c` override, which Codex applies even when it ignores `config.toml`, since an override of a legacy key takes precedence for its invocation ([command reference](https://learn.chatgpt.com/docs/cli/reference)). Use `--codex-sandbox mxc` or `--codex-sandbox unelevated` to run the canary on another implementation. It also sets `-c approval_policy=never` beside `--sandbox workspace-write`, as OpenAI asks of a non-interactive run: `codex exec` takes no `--ask-for-approval`, and the top-level `codex`'s flags do not all reach a subcommand, so it stays a `-c` override. If Codex still refuses every command, the canary's `BLOCKED` line names the mode it used and points here.

## Subagents and hooks

Codex starts subagents with its `spawn_agent` tool, and a custom agent is a TOML file under `~/.codex/agents/` or a project's `.codex/agents/` that names its own `model` and `model_reasoning_effort` ([Subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents)). `spawn_agent` also takes a `model` and a `reasoning_effort` for one subagent when a skill's instructions ask for them, with `fork_turns` set to `none`, since a subagent that inherits the whole conversation inherits its model and effort too. The code reviews use this: on Codex, `prepare` prints an `EFFORT <selector> <id> <effort>` line after a role whose specialist or configuration sets a reviewer effort, and the session starts that role's subagent at it. Codex takes its own model identifiers rather than the Claude aliases a reviewer profile names, so a reviewer still starts on the session's model, and `prepare` prints a `NOTE` for a role that asks for another.

Codex also runs hooks, on by default, and a `PreToolUse` hook can deny a shell, `apply_patch`, or MCP call ([Hooks](https://learn.chatgpt.com/docs/hooks)). By default, a hook that fails, times out, or returns output Codex does not support lets the call through; a hook that sets `onFailure` to `block` stops it instead ([Codex's releases](https://github.com/openai/codex/releases)). A Codex agent file cannot declare a hook, though, so a hook applies to the whole session, and one that is not managed runs only once the user trusts it with `/hooks`. In Claude Code, the reviewer agent declares the reviewer guard as its own hook and blocks the call when the guard fails or times out, so a reviewer there makes no call its guard has not allowed. A Codex agent file's `sandbox_mode` and `approval_policy` do not override the session's either, so it cannot make a reviewer read-only. So a Codex reviewer starts as a native subagent without the guard, its prompt its only boundary. [Runtime support](skills.md#runtime-support) names the capability the reviews lack as `fail-closed-agent-hooks`, and the decision is in [Design](design.md).

Do not add the reviewer guard to Codex's hooks yourself: it reads [Claude Code's tool calls](https://code.claude.com/docs/en/hooks), so it would refuse the shell commands of your own session and let a reviewer's `apply_patch` edits through. Review a pull request whose author you do not trust in Claude Code.

These are the pages this was read from, beside the spawn tool's own instructions, which `codex debug prompt-input` prints without a model ([command reference](https://learn.chatgpt.com/docs/cli/reference)):

- [Hooks](https://learn.chatgpt.com/docs/hooks), where https://developers.openai.com/codex/hooks now leads
- [Subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents), where https://developers.openai.com/codex/subagents now leads

## Who approves leaving the sandbox

A command the sandbox refuses runs outside it only once it is approved, by you or by Codex's automatic reviewer, a separate model that decides without asking you. `approvals_reviewer` in Codex's configuration chooses between them: `user` keeps the decision with you, and `auto_review` gives it to the reviewer ([Approvals and security](https://learn.chatgpt.com/docs/agent-approvals-security)). While nothing sets it, Codex defaults to the automatic reviewer for a session that may write in the workspace and uses OpenAI's own endpoint, and to you otherwise ([Codex's releases](https://github.com/openai/codex/releases)). To be asked yourself, set it in `~/.codex/config.toml`, above the file's first table:

```toml
approvals_reviewer = "user"
```

A trusted project's own `.codex/config.toml`, a command-line option, or your organization's managed policy can still choose the automatic reviewer ([configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)). `codex exec` never asks you: the command fails unless the automatic reviewer is the one to decide and approves it. With `approval_policy = "never"`, nobody is asked, and the command fails.

## Network access

Codex runs commands with network access turned off by default, on every platform ([Approvals and security](https://learn.chatgpt.com/docs/agent-approvals-security)). A skill whose script calls GitHub through `gh`, or fetches with Git, therefore cannot reach it from the sandbox: you or Codex's automatic reviewer must approve each such command to run outside the sandbox, and `codex exec`, which never asks you, fails it unless that reviewer approves it, as [Who approves leaving the sandbox](#who-approves-leaving-the-sandbox) says. The [Runtime support](skills.md#runtime-support) table marks these skills partial on Codex, lacking `sandbox-network`. Two routes let them reach the network: one keeps every command in the sandbox and opens the network to all of them, the other opens it to the commands you name by running them outside the sandbox.

To let every sandboxed command reach the network, name a [permission profile](https://learn.chatgpt.com/docs/permissions) that turns it on as your default, in `~/.codex/config.toml`, with `default_permissions` above the file's first table:

```toml
default_permissions = "skills-network"
[permissions.skills-network]
extends = ":workspace"
[permissions.skills-network.network]
enabled = true
```

`extends = ":workspace"` keeps the built-in `:workspace` profile's file rules, which let a command write in the workspace and the temporary directories but not in a repository's `.git`, so a `git fetch` reaches its remote and still cannot store what it fetched until [the write is allowed too](#writing-outside-the-workspace), and `network.enabled` opens the network to every command under the profile. Without the `network_proxy` feature, Codex applies no domain rules to that network ([configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)). `codex debug prompt-input` says `Network access is enabled` once the profile is read. To confirm that `gh` reaches GitHub from the sandbox, without starting a model:

```powershell
codex sandbox --permission-profile skills-network -- gh api rate_limit --jq .rate.limit
```

It prints your hourly API limit, which is `60` when `gh` runs without your sign-in, as under the elevated sandbox below, and an error from `api.github.com` while the network is off.

Permission profiles do not combine with the older sandbox settings, as the `default_permissions` entry of the [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference) warns: set either `default_permissions` and its `[permissions]` tables, or `sandbox_mode` and `[sandbox_workspace_write]`, never both, since a `sandbox_mode` in a loaded configuration file, or a `--sandbox` flag, makes Codex use the older settings instead. The older form of the same setting is the `sandbox_workspace_write.network_access` key:

```toml
[sandbox_workspace_write]
network_access = true
```

`codex --sandbox workspace-write debug prompt-input` says `Network access is enabled` once the setting is read, and `Network access is restricted` before. To confirm that `gh` reaches GitHub from the sandbox with your sign-in, without starting a model, run the command below. `codex sandbox` takes no `--sandbox`, and the top-level `codex --sandbox` does not reach it, so the mode stays a `-c` override there:

```powershell
codex sandbox -c sandbox_mode=workspace-write -- gh api rate_limit --jq .rate.limit
```

It prints your hourly API limit; a `proxyconnect` error means the network is still off. With the unelevated sandbox, the commands run as you, so `gh` finds your sign-in. With the elevated sandbox, they run as a separate Windows user, which may not find a sign-in stored for your account; run the command above to see.

To open the network to one skill alone, add a prefix rule with the decision `allow` to a rules file, such as `~/.codex/rules/default.rules`, and restart Codex ([Rules](https://learn.chatgpt.com/docs/agent-configuration/rules)). A rule matches the command Codex starts, not the commands that command starts, and these skills run `gh` and `git fetch` from their scripts, so a rule for `gh` or `git fetch` never applies to them: name the skill's script command instead, as its deployed `SKILL.md` writes it, its program, switches, and script path each one item of the rule's `pattern`:

```text
prefix_rule(pattern = ["python", "-B", "<skills>/repo-cleanup/scripts/repo_cleanup.py"], decision = "allow")
```

The script then runs outside the sandbox without asking, as you, with whatever arguments follow: it reaches the network and finds your `gh` sign-in, under the elevated sandbox too, and it can write anywhere you can. That is narrower than a profile or `network_access` in which commands it reaches, and wider in what those commands may do. To confirm that the rule matches, without starting a model:

```powershell
codex execpolicy check --pretty --rules "$HOME/.codex/rules/default.rules" -- python -B '<skills>/repo-cleanup/scripts/repo_cleanup.py'
```

It prints `"decision": "allow"` and the prefix that matched, and no matched rule when the pattern and the command differ. The runtime canary runs Codex with `--ignore-rules`, so it does not exercise this route.

## Writing outside the workspace

Codex's default sandbox lets a command write in the working directory and the temporary directories, and refuses every other write. Inside the working directory it also keeps the `.git`, `.agents`, `.codex`, and `.aws` folders read-only, and for a linked worktree the git folder its `.git` file names ([Approvals and security](https://learn.chatgpt.com/docs/agent-approvals-security)). So from the sandbox a skill cannot change a store in your home folder, such as the code-review state, the flag store, or a Claude Code memory store, nor a file your configuration puts elsewhere, nor a branch, a ref, or what a `git fetch` brings back, nor a skill or a setting a repository keeps in `.agents` or `.codex`. You or Codex's automatic reviewer must approve the command to run outside the sandbox, and `codex exec`, which never asks you, fails it unless that reviewer approves it, as [Who approves leaving the sandbox](#who-approves-leaving-the-sandbox) says. The [Runtime support](skills.md#runtime-support) table marks these skills partial on Codex, lacking `write-outside-workspace`. These routes let them write, as with the network.

To run one skill's commands outside the sandbox, add a prefix rule for its script, as [Network access](#network-access) shows. Codex then runs that script as you, outside the sandbox and without asking, whatever arguments follow ([Rules](https://learn.chatgpt.com/docs/agent-configuration/rules)): it can write anywhere you can, not only in the store it keeps, and it reaches the network too. It is the one route here that also covers a skill that changes many repositories, such as `repo-cleanup`, or your installed skills, such as `update-coding-agent-skills`.

To keep every command in the sandbox and open the folders you name to all of them, list each one with `"write"` in the `filesystem` table of a [permission profile](https://learn.chatgpt.com/docs/permissions), such as the one that opens the network:

```toml
default_permissions = "skills-write"
[permissions.skills-write]
extends = ":workspace"
[permissions.skills-write.filesystem]
"~/.coding-agent-skills/code-review" = "write"
[permissions.skills-write.filesystem.":workspace_roots"]
".git" = "write"
```

Add the folders your code-review configuration names, and for `curate-agent-memory` the project's memory folder. The last table opens the `.git` folder of the repository you start Codex in. For a linked worktree, name the `.git` folder of the main checkout by its path in the first table instead, since the worktree's own `.git` is a file that points there. Leave the `.git` lines out unless a skill needs them: whatever may write a repository's `.git` can add a hook or a setting that runs a program the next time you use git there, outside the sandbox.

With the older sandbox settings, which do not combine with a profile, name the same folders, `.git` included, by their full paths in `writable_roots`:

```toml
[sandbox_workspace_write]
writable_roots = ["/home/<user>/.coding-agent-skills/code-review"]
```

To confirm a folder is open, without starting a model, make a file there from the sandbox and delete it afterwards:

```bash
codex sandbox --permission-profile skills-write -- touch "$HOME/.coding-agent-skills/code-review/probe"
```

It prints nothing when the write is allowed, and `Operation not permitted` or `Permission denied` when it is not. With the older settings, pass `-c sandbox_mode=workspace-write` in place of the profile.

## Python app execution aliases

Windows registers `python.exe` and `python3.exe` as app execution aliases: 0-byte reparse points in `%LOCALAPPDATA%\Microsoft\WindowsApps`. Every Windows install has them as Microsoft Store stubs, whichever Python installer you use, and the [Python install manager](https://docs.python.org/3/using/windows.html) replaces them with its own. Codex's sandbox cannot start either kind, and every skill script that runs `python` fails with:

```text
Program 'python.exe' failed to run: The file cannot be accessed by the system
```

Turn off those two aliases under **Settings > Apps > Advanced app settings > App execution aliases**, so that `python` resolves to a real executable: the install manager's launcher in `%LOCALAPPDATA%\Python\bin`, or the `python.exe` the classic installer put on your `PATH`. With the install manager, keep its `py` and `pymanager` aliases on. Check the result with `python deploy.py check` in a new terminal: its `python command` line is `FOUND` with the program `python` runs, your Python installation, and `UNUSABLE` while that is an alias in `WindowsApps`, naming the alias and this section.

Moving your Python installation ahead of `WindowsApps` in your user `PATH` is not always enough. Some installers also add `WindowsApps` to the system `PATH`, which Windows searches before the user `PATH`, so the aliases still win. Turning the aliases off works regardless of `PATH` order.

## PowerShell app execution alias

On Windows, Codex CLI runs every shell command through `pwsh` when it finds one on `PATH`, and through Windows PowerShell (`powershell.exe`) otherwise. WinGet's `Microsoft.PowerShell` package now installs the packaged (MSIX) PowerShell by default, and its `pwsh` is an app execution alias in `%LOCALAPPDATA%\Microsoft\WindowsApps`. No Codex sandbox can start a packaged app, so every command fails before it starts, even the one that reads a skill:

```text
windows sandbox failed: CreateProcessAsUserW failed: 5 (Access is denied.)
```

Unlike Python's aliases, turning this one off leaves no `pwsh` at all, so replace the packaged PowerShell with its MSI build:

```powershell
winget uninstall --id Microsoft.PowerShell
winget install --id Microsoft.PowerShell --installer-type wix
```

Then open a new terminal and run `python deploy.py check`: its `pwsh command` line is `FOUND` with the `pwsh` in `C:\Program Files\PowerShell\7`, and `UNUSABLE` while `pwsh` is the alias, naming this section. With no `pwsh` on `PATH`, `check` prints no such line, since Codex then uses Windows PowerShell, which its sandbox starts; the validation suite still needs PowerShell 7.
