---
name: deploy
description: "Deploy: public web deploy, staging to production, headless agent cron jobs, toolkit install and update."
user-invocable: true
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Agent
routing:
  force_route: true
  not_for: "code review (use review), security scanning (use security)"
  triggers:
    - "deploy website"
    - "deploy site"
    - "go live"
    - "public site"
    - "public website"
    - "static site"
    - "landing page"
    - "make it public"
    - "make public"
    - "set up https"
    - "nginx public site"
    - "host a website"
    - "use my domain"
    - "website online"
    - "put online"
    - "put this online"
    - "put site online"
    - "serve this website"
    - "point my domain"
    - "promote to production"
    - "staging to production"
    - "push staging to prod"
    - "deploy to production"
    - "update the toolkit"
    - "pull and install"
    - "git pull and install"
    - "create cron job"
    - "scheduled task"
    - "fish shell"
  category: infrastructure
  pairs_with:
    - assessment
    - pr-workflow
---

# Deploy Skill

| Signal | Section |
|--------|---------|
| Deploy a site, HTTPS, nginx, go live, public site | A. Public Web Deploy |
| Promote staging to production, deploy to prod | B. Staging to Production |
| Scheduled task, cron job, recurring agent task | C. Scheduled Agent Jobs |
| Fish shell config | D. Shell Configuration |
| Install or update the toolkit, verify setup, health check | E. Toolkit Install |

Give every wait and health check a timeout. A check over zero targets proves nothing.

## A. Public Web Deploy

- Serve through nginx, Caddy, or a managed host, never a raw dev server. App backends and local previews bind to `127.0.0.1`.
- Public exposure, web server, TLS, and firewall changes need approval for that target when the project's or account's `AGENTS.md` says so.
- Before you call it live, check from outside: HTTP redirects to HTTPS, `/.env` and `/.git/config` return 403 or 404, `ss -tlnp` shows no app port on a public address, and certificate renewal passes a dry run.

- To stop a background server, find the process that holds the port with `ss -tlnp`, stop that one, then check the port is free. `$!` after `nohup` can be the wrapper: once, `kill $!` returned success while the public listener stayed up.

## B. Staging to Production

Promote only what staging already proved. The project's own deploy skill or runbook wins where it is more specific.

1. **Diff**: compare the staging build with production: commits, config, schema migrations, and environment variables (names only, never values). Gate: every difference is intended.
2. **Verify staging**: run the health checks and the main user journey, signed in as the test user where the app has accounts. Gate: all pass on the exact build you will promote.
3. **Snapshot**: record the current production version and back up any data a migration touches. Gate: rollback target written down.
4. **Deploy**: promote the same build, not a rebuild.
5. **Verify production**: health checks, the main journey, and logs for new errors. Gate: all pass.
6. **Report**: what shipped, the checks and their results, and the exact rollback command.

Production deploys need an explicit request for that target, per `AGENTS.md`.

## C. Scheduled Agent Jobs

Load `references/headless-cron-creator.md`. Every crontab change goes through `~/.claude/scripts/crontab-manager.py`, and the user confirms the entry before you install it. An ordinary shell job uses the same script for its crontab entry; it needs a lock, absolute paths, and a log.

## D. Shell Configuration

Check which shell the user runs before you edit anything: Fish does not read Bash or Zsh syntax. Back up the config file and test the change in a new shell before you replace it.

## E. Toolkit Install

Load `references/install.md` to diagnose or repair an install.

To update an existing install:

1. Run `git pull --ff-only` in the toolkit checkout and in each private overlay repo listed in `~/.claude/vexjoy/overlays.json`. Stop and report on local changes or conflicts instead of overwriting them.
2. Run `./install.sh`, then `./install.sh --dry-run`. Gate: the dry run shows no pending changes for any runtime or account.
3. Run `python3 ~/.claude/scripts/install-doctor.py check`.
4. Report the new commit for each repo, what the install changed, and any doctor findings.
