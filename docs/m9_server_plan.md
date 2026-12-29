# M9: NeuroScanAI on a rented GPU server

Report of 30 December 2026, branch `m9-server`. The full instructions are in [deploy/RUNBOOK.md](../deploy/RUNBOOK.md); A1, B3 and so on are its parts.

## 1. The practice run today (before 4 p.m.)

**First thing in the morning, because it can take hours:** A1 (Cloudflare account, domain, nameservers at Namecheap).

1. **Repair one line in your laptop's `.env`.** Two settings run together: `INFERENCE_MIRRORING=autoAUDIT_HEAD_KEY=...`. Open `.env` in
   VS Code, put the cursor before `AUDIT_HEAD_KEY`, press Enter, save. Until then the app does not start on this laptop.
2. **Do A2** (tunnel). A5 (Brevo) and A6 (Google) can be skipped today and added later: the app runs without them.
3. **Models zip (A4):** it is made already: `D:\project\neuroscanai-app\out\m9\neuroscan_models.zip` (1.92 GB). Upload it to Google Drive,
   share it as "Anyone with the link", copy the link. Start this early too, the upload takes a while.
4. **RunPod (A7, B2):** 25 USD of credit, Secure Cloud, RTX 4090, CUDA filter **13.0 and higher**, Ubuntu 22.04 or 24.04, container disk
   **80 GB**, volume 10 GB. Write down the time.
5. **Install (B3)**, in the web terminal, one line at a time:
   ```
   apt-get update -qq && apt-get install -y -qq tmux curl
   tmux new -A -s setup
   curl -fsSL -o setup_server.sh https://raw.githubusercontent.com/nzukhrof-ai/neuroscanai-app/m9-server/deploy/setup_server.sh
   bash setup_server.sh
   ```
   GitHub token: only Enter. Then the zip link and the tunnel token. Brevo and Google: paste, or only Enter.
6. Wait for **FINISHED**. Write down the time and the table of seconds. A step fails? Run `bash setup_server.sh` again; twice the same: part E.
7. **Visit (B4):** open https://neuroscanai.space, make an account, upload a public 3D demo case and a 2D image, open the report and the PDF, look at it
   on a phone with mobile data. Without Brevo the link to confirm the account comes from `bash /opt/neuroscan/app/deploy/last_email.sh`.
   Is the domain not Active yet? "The practice run" in the runbook says how to look without it.
8. **Backup (D1):** `bash /opt/neuroscan/app/deploy/backup.sh`, download the file, compare the size.
9. **Restore (D3):** make a second account, restore the backup: the second account must be gone, the first must work.
10. `stop.sh`, `start.sh`, wait 3 minutes, `status.sh`: "Everything is fine."
11. **Terminate the pod (D4)** and look at Billing. "Stop" is not enough: it goes on costing money and erases the app anyway.

**If time runs short:** steps 4 to 6 matter most. They are the only parts that could not be tested without a real GPU.
What to send to Claude before 7 p.m. if something fails: the lines from "STOPPED" on (they hold no secrets).

## 2. What you must create today

| What | Runbook | Needed? |
|---|---|---|
| Cloudflare account, domain moved there, tunnel and its token | A1, A2 | yes, for the public address |
| Google Drive link to the models zip | A4 | yes |
| RunPod account with credit | A7 | yes |
| Brevo account, domain records, SMTP key | A5 | no; without it you read the emails on the server |
| Google: origin, redirect address, home page, "In production" | A6 | no; without it there is no Google button |
| GitHub token | A3 | no; the repository is public |
| A backup passphrase in your password manager | D1 | yes |

## 3. What was built

- `deploy/setup_server.sh`: checks the GPU, asks its questions at the start, installs everything, starts it, analyses one drawn scan and prints
  the seconds. Safe to run again.
- `start.sh`, `stop.sh`, `status.sh`, `backup.sh`, `restore.sh`, `last_email.sh`, `email_off.sh`.
- Settings in `.env` for the public address, a real mail server, Cloudflare's visitor address and shared Wi-Fi. Localhost is unchanged.
- From 16 GB of graphics memory on, the 3D models and the report model both stay loaded (D257).
- Page `/about` (Google asks for a home page), privacy notice for the server, 95 MB upload limit on the server's page.
- CI: ShellCheck, and "Server install", which installs the server on a fresh Ubuntu 22.04 and 24.04 and uses it.

Why it is built this way: D256 and D257 in `docs/decisions.md`.

## 4. Test results

| Check | Result |
|---|---|
| Backend tests (laptop, the complete suite) | 2616 passed, 0 failed, 11 skipped (10 need the real models, demo files or language model; 1 is for Linux only) |
| Frontend tests (Vitest) | 546 passed |
| Browser tests (Playwright, on GitHub) | 187 passed |
| ruff, mypy, bandit, eslint, TypeScript, production build, pip-audit, npm audit, Gitleaks | passed |
| ShellCheck on all scripts | clean |
| Semgrep | clean, after two findings in the helper programs were fixed |
| Server install on a fresh Ubuntu 22.04 **and** 24.04 (on GitHub, without a GPU) | passed, see below |
| PyTorch for the GPU inside the memory limit of the 2D process | fits: 5.0 of 8.2 GB |
| Models zip: made, and every file checked against the manifests | passed |

The server install test does this on an empty computer: refuses a missing, too small or too old GPU with a clear sentence; installs everything;
makes an account with the link from the email; checks secure cookies, HSTS and Cloudflare's visitor address; makes a backup, refuses a wrong
passphrase, restores; runs the installer a second time and finds the same keys and accounts; stops and starts everything.

It found real mistakes, all fixed: the second run of the installer would have been refused, Redis did not build, the command for the models zip
in the runbook did not work, and a password with `${` in it would have been changed.

**Not tested, because it needs a real GPU or your accounts:** PyTorch on the graphics card, the language model on the server, the warm-up
analysis, the Cloudflare Tunnel, real emails, Google sign-in on the new address, the download from Google Drive, RunPod itself, Ayesha's laptop.

## 5. Decisions I made

1. **No token.** The repository is public, so the installer downloads the code without one. A token still works if you make it private.
   `docs/progress.md` and the CI file call the repository private: please check that public is what you want.
2. **Redis is built from its official release** with a fixed checksum: Redis' own package source refused the test computer, and Ubuntu 22.04's
   Redis is too old.
3. **Brevo and Google are optional.** Without Brevo, emails stay on the server and `last_email.sh` shows the newest.
4. **Our own Caddy on the server**, so the tunnel needs only one address, `127.0.0.1:18080`. No port is open to the internet.
5. **tmux instead of systemd:** a RunPod container has no systemd. Each program is started again when it ends.
6. **Limits for one address are five times higher on the server**, because all visitors of the open house may share one Wi-Fi.
7. **The backup is locked with a passphrase**, because it holds the key that opens the scans. The passwords of Brevo, Google and Cloudflare are not in it.
8. **Restore keeps the replaced database and files** beside the new ones, in case the wrong backup was chosen.
9. **The warm-up scan is drawn from the brain atlas**, so no patient data. It passes the brain check (0.998, needed 0.5).
10. **A mistake in `.env` is reported without the value**, because the value can be a key.
11. **A password that contains `${` is refused**, because the app would read it wrongly.
12. **`main` was not touched** and no pull request was opened. The installer uses the branch `m9-server`; keep that branch until after the open house.
13. **The install test runs on GitHub** and not on the laptop, because drive C: is full.

## 6. Things you should know

- **Drive C: of the laptop is full** (about 2 GB free). It ran out completely during this work; the local Docker database stopped for some
  minutes and recovered by itself. I moved two test folders of my own from C: to `out\moved-from-temp` (you can delete that folder). About 3 GB
  of older test folders are still in `C:\Users\hp\AppData\Local\Temp\pytest-of-hp`; I did not make them in this session, so I left them.
- **Your `.env` line** (section 1, step 1): a part of that local `AUDIT_HEAD_KEY` was shown in my working output. It protects only the audit log on
  this laptop. The server gets its own new keys.
- Docker Desktop is running because I started it. I also downloaded four small test images: `ubuntu:22.04`, `koalaman/shellcheck`,
  `koalaman/shellcheck-alpine`, `hello-world`. The last two were not on your list; they are harmless and can be deleted.
