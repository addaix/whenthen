# Handing a package's schedule to whenthen

For a package that installs its own launchd agent, systemd timer or crontab line so that one of its commands runs on a schedule. After the change the package still owns the command; whenthen owns the when. The package loses its plist template, its installer and its "is my job loaded" reader, and gains catch-up after sleep, a time limit, run records and one place (`whenthen status`) where a failure shows.

## What moves, and what does not

| The package's job | Moves? |
|---|---|
| a command on an interval of a minute or more, or on a calendar rule | yes |
| a long-running process the OS keeps alive (launchd `KeepAlive`, a systemd service) | no: that is a service, not a schedule |
| an interval shorter than a minute | no: the tick is once a minute |
| a job that must run when nobody is logged in, on macOS | not with the launchd clock, which lives in the user's session; say so and leave it |

## The change, in the package

1. **One command, no questions.** The scheduled thing is one non-interactive command with documented exit codes (0: done). If today's agent runs a shell wrapper, fold what the wrapper did into the command or keep the wrapper as a script the package ships.

2. **Ship a vocabulary entry** as package data, so the job is named for what it does and an agent can find it (`whenthen intents`):

   ```json
   {
     "key": "refresh-index",
     "command": "{python} -m mypackage refresh {target?}",
     "phrases": ["refresh the index", "update the index"],
     "description": "Rebuild what changed. Exit 0: done; 1: a retry may help; 2: needs a person.",
     "contributed_by": "mypackage"
   }
   ```

   `{python}` is the interpreter that adds the job; `{name}` is a required parameter and an argument that is exactly `{name?}` an optional one.

3. **The install verb registers a job** when whenthen is there, and does what it did before when it is not, so a user without whenthen loses nothing:

   ```bash
   whenthen intent-add --from <the entry's file> --replace
   whenthen add mypackage-refresh --intent refresh-index --every 1h --timeout 20m \
     --source "mypackage install-schedule" --quote "<the request, in the words it was made>" --dry-run
   ```

   Read the `echo` line of the dry run, then run it again without `--dry-run`. In this order: stop the package's old OS entry (boot it out), add the job, run it once (`whenthen run mypackage-refresh`) when running it now is harmless, and only then remove the old entry's file. If the run fails, remove the job and load the old entry again. "whenthen is there" means `python -m whenthen --help` succeeds under the interpreter the package runs in; do not make whenthen a hard dependency for this (a package that later does may drop its own installer: see below).

4. **The status verb asks whenthen**: `whenthen show mypackage-refresh` gives the state, the next time and the latest runs; `whenthen runs` and `whenthen log` the rest. Report "scheduled by whenthen" and those facts in place of the launchd or systemd state.

5. **Remove what would put the old entry back.** Search the package, its skills and its setup verbs for anything that installs or re-loads the old entry when it is missing (a `setup` that installs the timer as a side effect, a skill line saying "if `launchctl list` shows nothing, run install", a doctor that reports the label as absent). Each must look for the whenthen job first. Two schedulers running the same command is the failure this step prevents.

6. **Tests**: the install verb with whenthen present registers exactly one job with the expected trigger and removes the old entry; without whenthen it behaves as before; the status verb reads the job. Fake the OS scheduler and give whenthen a scratch data root (`WHENTHEN_DATA_DIR`); never touch the real one in a test.

## When the package's own installer may go

Keep it while whenthen is not a dependency of the package: it is what a user without whenthen has. A package may delete its plist, unit and crontab templates once whenthen is a declared dependency of whatever offers the install verb (the package itself, or the extra that verb asks for by name) and every machine you know it runs on has its job under whenthen. The release that deletes them keeps a verb that unloads an old entry (launchd boot out, `systemctl --user disable --now`, the crontab line) and then removes its files, so an upgrade does not leave two schedulers: removing a file alone does not stop what is already loaded. The move is the same on Linux: the first `whenthen add` installs a crontab line, or a systemd user timer where there is no `crontab`, so a package needs no platform branch of its own. Without lingering (`loginctl enable-linger`) a systemd user timer stops at logout.

## What a job gets when it runs

`HOME`, `USER`, the `PATH` of whoever added the job, and what `--env NAME=value` and `--env-file <path>` add. Nothing from a shell profile. So:

- every variable the old entry set goes on the `add` line by name (`--env`); a variable holding a secret goes in a file only the user can read (`--env-file`), or in the Keychain on macOS, never in `--env`;
- a working directory goes in `--cwd`;
- a log file that other code reads (a status verb, a page) is either written by the command itself or replaced by `whenthen log`.

On macOS the launchd clock gives a run what the logged-in user has, the login Keychain included; the cron clock does not (`whenthen clock` says which is installed).

## Choices to make per job

- **A time limit** (`--timeout`): the old entry had none, and a hung run then blocks every later one. Pick several times the usual run time.
- **Jobs due in the same minute**: the tick starts them in the same second. Give those that use the same host or the same files different `--delay` values.
- **Late runs**: by default an occurrence missed while the machine slept runs once on waking. `--grace 1h` skips it instead when it would be too late to be useful.
- **Machines**: a job runs on the machine where it was added. A package that runs on several adds its job on each.

## Checking the move

`whenthen status` is `ok` when the clock ticks and no job is failing or overdue. After a day, `whenthen runs <job>` should show the expected number of `ok` runs started by the tick, and the old entry should be neither loaded nor on disk.

Compare how long a run takes, too, on the day of the move: `duration_s` of a run started by the tick (not one you started by hand, which runs with your shell's priority) against what the old entry's log shows. A job that became several times slower is being limited or is contending with another one, and a slow job that reaches its `--timeout` is stopped on every run while `whenthen status` still shows the clock ticking. Look at this within the hour for a job that runs every minute; a daily check is too late for it.
