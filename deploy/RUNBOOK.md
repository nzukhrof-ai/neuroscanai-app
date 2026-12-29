# Runbook: NeuroScanAI on a rented GPU server

For the open house on Saturday 2 January 2027. Follow the numbers from top to bottom. You need no programming and no Claude.

- **Laptop** = your own computer. **Server** = the rented computer with the GPU.
- Grey boxes are commands. Copy one line, paste it into the server's terminal (right click, or Ctrl+Shift+V), press Enter, wait
  until it is done, then take the next line.
- Text you paste at a **hidden** question does not appear on the screen. That is normal. Paste once and press Enter.
- Never put a token, key or password into a chat, an email, a screenshot or the repository. Your password manager is the place.

| Part | When | What |
|---|---|---|
| A | once, today | accounts, domain, email, Google, models zip |
| B | practice, and every event | rent a server and install |
| C | event day | the routine from 2 hours before until the end |
| D | whenever | backup, restore, stop or terminate |
| E | when something fails | table of problems |
| F | plan B | Ayesha's laptop |

**Start with A1 and A2**: the domain change can take from minutes to 24 hours. Everything else can be done meanwhile.

---

## Part A. Once

Keep a page in your password manager called "NeuroScanAI server". These go in it: tunnel token, Brevo login and key,
Google client ID and secret, link to the models zip, backup passphrase.

### A1. Cloudflare account and the domain

1. Open https://dash.cloudflare.com/sign-up and make an account. Turn on two-factor authentication.
2. Choose **Add a domain** (or "Onboard a domain"), type `neuroscanai.space`, choose the **Free** plan.
3. Cloudflare lists the DNS records it found. **Delete the old Namecheap parking records**:
   - the **A** record with the name `neuroscanai.space` (or `@`),
   - the **CNAME** record with the name `www` that points to `parkingpage.namecheap.com`,
   - any "URL redirect" record.

   Leave **MX** and **TXT** records if there are any.
4. Cloudflare shows two **nameservers**, for example `anna.ns.cloudflare.com`. Keep this page open.
5. Open https://www.namecheap.com, sign in, **Domain List**, **Manage** beside `neuroscanai.space`.
6. Under **Nameservers** choose **Custom DNS**, enter the two Cloudflare names, press the green tick.
7. Back in Cloudflare press **Continue** / **Check nameservers**. When the domain says **Active**, you also get an email.
8. In Cloudflare, inside the domain:
   - **SSL/TLS > Edge Certificates**: turn on **Always Use HTTPS**.
   - **Scrape Shield** (or **Security > Settings**): turn **off** "Email Address Obfuscation".
   - **Speed > Settings**: "Rocket Loader" stays **off**.
   - **Analytics & Logs > Web Analytics**: if the domain is listed there, turn it **off**. Our privacy notice says that there are no
     trackers.

### A2. The tunnel

The tunnel connects the domain to whatever server runs our script. You make it once; every new server uses the same token.

1. In the Cloudflare dashboard open **Networking > Tunnels** (older menu: **Zero Trust > Networks > Tunnels**).
2. **Create a tunnel**. If it asks for the kind: **Cloudflared**. Name: `neuroscan`. Save.
3. It shows an install command that ends in a very long text starting with `eyJ`. **That text is the tunnel token.** Copy it into your
   password manager. Do not run the command.
4. Open the tunnel, **Routes** (older: "Public Hostname"), **Add route > Published application**:

   | Field | Value |
   |---|---|
   | Subdomain | leave empty |
   | Domain | `neuroscanai.space` |
   | Path | leave empty |
   | Type / Service | `HTTP` |
   | URL | `127.0.0.1:18080` (in one field: `http://127.0.0.1:18080`) |

5. Save. Cloudflare makes the DNS record itself. If it says that a record exists already, an old parking record is still there: delete it
   (A1 step 3) and save again.

Until a server runs, https://neuroscanai.space shows **error 1033**. That is right.

### A3. GitHub token: not needed now

The repository is public (30 December 2026), so the server can download the code without a token. **Skip this part.** Only if you make the
repository private one day:

1. Sign in to GitHub as `nzukhrof-ai`. Open **Settings > Developer settings > Personal access tokens > Fine-grained tokens**.
2. **Generate new token**. Name: `server read only`. Expiration: 7 days.
3. **Repository access: Only select repositories**, choose `neuroscanai-app`.
4. **Permissions > Repository permissions > Contents: Read-only**. Nothing else ("Metadata: Read-only" is added by itself).
5. Generate, copy the token (`github_pat_...`) into your password manager. In B3 paste it at the first question. Line 3 of B3 needs it too:
   `curl -fsSL -H "Authorization: Bearer THE-TOKEN" -H "Accept: application/vnd.github.raw+json" -o setup_server.sh "https://api.github.com/repos/nzukhrof-ai/neuroscanai-app/contents/deploy/setup_server.sh?ref=m9-server"`

### A4. The models zip

On the laptop where the models are (`D:\models`), in PowerShell, from the repository folder:

```
git fetch origin
git switch m9-server
git pull
cd backend
uv run python ..\deploy\tools\make_models_zip.py D:\neuroscan_models.zip
```

It must print eight lines with OK and then the size (about 1.8 GB). Then:

1. Upload `D:\neuroscan_models.zip` to your Google Drive.
2. Right click > **Share** > General access: **Anyone with the link**, Viewer. **Copy link** into your password manager.
3. The zip holds text of the reference papers and our models. Do not publish the link, and set the sharing back to **Restricted** after the
   event.

Dropbox links and direct links to a file work too.

### A5. Email (Brevo)

Without this the app still runs, but emails are not sent (see "Without email" in E).

1. Make a free account at https://www.brevo.com and complete the profile. Brevo sometimes checks new accounts by hand before they may send.
2. **Settings > Senders, domains & IPs > Domains > Add a domain**: `neuroscanai.space`. Choose the automatic way with Cloudflare, or copy
   the records it shows into **Cloudflare > DNS > Add record**. If a record has a switch "Proxy status", set it to **DNS only** (grey
   cloud). Press **Authenticate** until it says authenticated.
3. **Senders > Add a sender**: name `NeuroScanAI`, address `no-reply@neuroscanai.space`.
4. **Settings > SMTP & API > SMTP**: copy the **Login** (it can look like `123abc@smtp-brevo.com`). **Generate a new SMTP key**, copy it.
   It is the key from the **SMTP** tab, not an API key.
5. **Settings > Security > Authorized IPs**: blocking of unknown IP addresses must be **off** for SMTP keys. Every rented server has a
   new address.

### A6. Sign in with Google

Without this the app still runs, only without the Google button.

1. Open https://console.cloud.google.com and choose the project you made for the localhost version (or make one: "NeuroScanAI").
2. **Google Auth Platform > Branding**:

   | Field | Exactly this |
   |---|---|
   | App name | `NeuroScanAI` |
   | Application home page | `https://neuroscanai.space/about` |
   | Privacy policy link | `https://neuroscanai.space/privacy` |
   | Authorized domains | `neuroscanai.space` |

   Upload **no logo**: a logo starts a check by Google that takes days.
3. **Data access**: only `openid` and `.../auth/userinfo.email`. Nothing sensitive.
4. **Clients > Create client > Web application** (or open the existing one and add these, keep the localhost lines):

   | Field | Exactly this |
   |---|---|
   | Authorized JavaScript origins | `https://neuroscanai.space` |
   | Authorized redirect URIs | `https://neuroscanai.space/auth/google/callback` |

   No slash at the end. Copy the **Client ID** and the **Client secret** into your password manager. A new client can take some minutes until
   it works.
5. **Audience > Publish app > Confirm**, so that it says **In production**. Otherwise Google may let in only the test users you listed.
   Before Google has checked the brand, its sign-in page can show `neuroscanai.space` instead of the name. That is fine.

### A7. RunPod account

1. Make an account at https://www.runpod.io, turn on two-factor authentication.
2. **Billing**: load a small credit, for example 25 USD. Turn automatic reloading **off**. The price for an hour stands beside every GPU
   before you rent. When the credit is used up, RunPod stops the server, so look at it before the event.

---

## Part B. Rent a server and install

### B1. Which GPU

| GPU | Memory | |
|---|---|---|
| **RTX 4090** | 24 GB | **First choice**: fast |
| **RTX A5000** | 24 GB | Good |
| **RTX 3090** | 24 GB | Good |
| **L4** | 24 GB | Good, slower |
| **RTX A6000**, RTX 6000 Ada, L40S, A40 | 48 GB | Good, more than needed |
| RTX 4000 Ada, RTX A4500 | 20 GB | Good |
| RTX A4000, RTX 4080 | 16 GB | Enough: everything still stays loaded |
| RTX 3060, 4070 | 12 GB | Only if nothing else is free: slower between scan and report |
| A100, H100, H200 | 40 GB and more | Works, but costs much more for no gain |
| **Avoid: anything under 12 GB** | | The script refuses it |
| **Avoid: V100, P100, P40, GTX cards** | | Too old for our CUDA 13 |
| **Avoid: AMD (MI300X ...), "CPU only"** | | Not NVIDIA |

Also needed: **Secure Cloud** (not Community Cloud), one GPU, 16 GB of RAM or more, **60 GB of disk or more**, NVIDIA driver 580 or newer.

### B2. Rent on RunPod

1. **Pods > Deploy**. Choose **Secure Cloud**.
2. **Additional filters > CUDA versions**: tick **13.0 and every higher one**. This gives a driver that is new enough.
3. Choose the GPU from the table, 1 GPU, **On-Demand** (never Spot: it can be taken away in the middle).
4. Template: the official **RunPod PyTorch** template with **Ubuntu 22.04 or 24.04**. Its own CUDA version does not matter, we install ours.
5. **Edit template** (or "Customize"): **Container disk 80 GB**, **Volume disk 10 GB** at `/workspace`. Leave the ports.
6. Tick **Start Jupyter Notebook** if it is offered. **Deploy**.
7. When it runs: **Connect > Web terminal** (or JupyterLab > Terminal). You see a line ending in `#`.

*TensorDock instead:* a virtual machine with Ubuntu 22.04 or 24.04 and a GPU from the table, 60 GB of disk, 16 GB of RAM. Connect with
the `ssh` command it shows, then type `sudo -i`. The rest is the same; `/workspace` does not exist there, so backups are in
`/opt/neuroscan/backups`.

### B3. Install

Have your password manager open. One line at a time:

1. ```
   apt-get update -qq && apt-get install -y -qq tmux curl
   ```
2. ```
   tmux new -A -s setup
   ```
   This keeps the installation alive when the browser tab closes. If you lose the window: open the terminal again and paste the same line.
3. ```
   curl -fsSL -o setup_server.sh https://raw.githubusercontent.com/nzukhrof-ai/neuroscanai-app/m9-server/deploy/setup_server.sh
   ```
   No message is good.
4. ```
   bash setup_server.sh
   ```

It first shows the GPU. If it says **STOPPED**, read the sentence: usually this server is not suitable. Terminate it (D4) and rent another.
Then it asks its questions, all at the start:

| Question | Answer |
|---|---|
| GitHub token (hidden) | only Enter (A3) |
| Link to the models zip | from A4 |
| Cloudflare tunnel token (hidden) | from A2 |
| Brevo SMTP login (hidden) | from A5, or only Enter to skip |
| Brevo SMTP key (hidden) | from A5 |
| Mail server, Port, Sender address | Enter, Enter, Enter |
| Google client ID, secret (hidden) | from A6, or only Enter to skip |

After "That was all" it runs by itself. Most of the time is downloads. At the end it analyses one made-up scan, prints the seconds of
every step, shows the status and says **FINISHED**.

Did a step fail, or did you skip or mistype something? Run line 4 again. It keeps everything and asks what to change; Enter keeps what is
there.

5. Is there a backup from an earlier event? Restore it now (D3).

### B4. Check it like a visitor

1. On the laptop open https://neuroscanai.space. You should see the sign-in page.
2. **Create account** with your own email address, open the link in the email (look in spam too), sign in.
3. If you use it: sign in with Google in a private window.
4. Upload a **public demo case** (BraTS) as a 3D study. Look at the result, the 3D view and the report. Download the PDF.
5. Upload a 2D demo image.
6. Open the site on a phone with mobile data, not the Wi-Fi.

Never upload a real patient's scan: the server is rented and the traffic passes through Cloudflare.

### B5. The commands you need

```
bash /opt/neuroscan/app/deploy/status.sh       what runs, what does not
bash /opt/neuroscan/app/deploy/stop.sh         stop the app (deletes nothing)
bash /opt/neuroscan/app/deploy/start.sh        start it again
bash /opt/neuroscan/app/deploy/backup.sh       make the backup file
bash /opt/neuroscan/app/deploy/last_email.sh   the newest email, only without Brevo
```

An administrator account, if you want to show the admin page: create the account, turn on two-factor authentication in Settings, then

```
cd /opt/neuroscan/app/backend && .venv/bin/python -m app.cli set-role --email YOUR@EMAIL --role admin
```

A researcher (Research page) is the same with `--role researcher`, without two-factor.

---

## The practice run

1. A1 to A7 are done, and Cloudflare says **Active**.
2. B2: rent an RTX 4090 (or the next from the table). Write down the time.
3. B3: install. Write down the time when it says FINISHED, and the table of seconds.
4. B4: all six checks.
5. D1: make a backup and download it.
6. Test the backup: create one more account on the website, then restore the backup (D3). The new account must be gone and the old one must
   work.
7. `bash /opt/neuroscan/app/deploy/stop.sh`, then `start.sh`, wait 3 minutes, then `status.sh`: "Everything is fine."
8. Test plan B on Ayesha's laptop (F).
9. D4: **terminate** the server. Look at **Billing**: no pod is running.

**Cloudflare is not Active yet?** Do the practice anyway. The installation and the warm-up do not need the domain. To see the pages: in
RunPod's **Connect** window copy the command "SSH over exposed TCP" (your SSH key must be in RunPod's settings), add
`-L 18080:127.0.0.1:18080` to it, run it on the laptop, and open http://localhost:18080 in Chrome. Google sign-in and the links in emails
do not work this way.

---

## Part C. Event day

| When | What |
|---|---|
| The day before | Look at the RunPod credit, that Brevo and the domain are fine. Charge Ayesha's laptop and test F |
| **2 hours before** | B2 and B3 on a new server, then D3 (restore) |
| 1 hour before | `status.sh` says "Everything is fine". B4 steps 1, 2, 4 and 6 |
| 15 minutes before | Analyse one demo case, so that everything is warm. Leave one finished result open in a tab |
| While presenting | Leave the server alone. One scan is analysed at a time; others wait in line. For visitors: make accounts, use demo scans only |
| Every 2 hours | `status.sh` |
| At the end | D1 backup, **download it**, compare the size, then D4 terminate |
| Afterwards | Set the models link back to "Restricted". Look at Billing |

Everybody on the same Wi-Fi counts as one address, so the limits for each address are five times higher than on a laptop (50 new accounts
in one hour). If "Too many requests" appears anyway, use a phone's hotspot or see E.

---

## Part D. Backup, restore, stop, terminate

### D1. Backup

1. ```
   bash /opt/neuroscan/app/deploy/backup.sh
   ```
2. Choose a passphrase of at least 12 characters, type it twice, save it in the password manager. **Without it the file is worthless.**
   The app is away for about a minute and starts again by itself; the models load for 1 to 3 minutes more.
3. Download the file. RunPod: **Connect > JupyterLab**, in the file list on the left `neuroscan-backup-....tar.gpg`, right click >
   **Download**. Or in the terminal `runpodctl send /workspace/neuroscan-backup-....tar.gpg` and on the laptop the `runpodctl receive ...`
   line it shows. TensorDock: `scp` from `/opt/neuroscan/backups/`.
4. Compare the size with the one the script printed. Keep a second copy, for example on a USB stick.

The file holds the accounts, the encrypted scans and reports, and the two keys that open them. The passwords of Brevo, Google and Cloudflare
are not in it.

### D2. How to see that a backup is good

The script opens the file again before it says OK. To be sure, restore it once (practice run, step 6).

### D3. Restore on a new server

1. Finish B3 first.
2. Upload the file: JupyterLab, the upload arrow above the file list (it lands in `/workspace`).
3. ```
   bash /opt/neuroscan/app/deploy/restore.sh /workspace/neuroscan-backup-DATE.tar.gpg
   ```
   Use the real file name: type `/workspace/neu` and press the Tab key.
4. Type `REPLACE`, then the passphrase. Wait 2 minutes, then `status.sh`.

People sign in with their old password. They must sign in anew, because the server has a new session key.

### D4. Stop or terminate?

| | What happens | Use it? |
|---|---|---|
| `stop.sh` | Only our app stops. The server runs on **and costs money** | For repairs |
| RunPod **Stop** | The container disk is **erased**: app, database and accounts are gone. Only `/workspace` stays, and it goes on costing a little | **No** |
| RunPod **Terminate** | Everything is deleted, nothing costs money any more | **Yes, after the backup is on your laptop** |

Terminate: **Pods > the pod > the bin symbol / Terminate > confirm**. Then look at **Pods**: the list is empty.

---

## Part E. When a step fails

First: `bash /opt/neuroscan/app/deploy/status.sh`. For the part that says PROBLEM, look at the end of its log, for example the worker's:

```
tail -n 50 /opt/neuroscan/logs/worker.log
```

Logs: `setup`, `api`, `worker`, `web`, `caddy`, `tunnel`, `ollama`, `redis`, `mailpit`. **The first remedy for almost everything:** `stop.sh`,
`start.sh`, wait 3 minutes, `status.sh`. The second: `bash setup_server.sh` again, Enter at every question. The third: a new server.
Do not repair for longer than 20 minutes before an event.

| What you see | What to do |
|---|---|
| "The NVIDIA driver ... is too old" | Terminate, rent again with the CUDA filter 13.0 and higher (B2 step 2) |
| "This GPU has ... MB" or no NVIDIA GPU | Terminate, take a GPU from the table |
| "PyTorch works on this GPU" failed | The card is too old or broken. Another server |
| "Only ... GB of disk are free" | Terminate, container disk 80 GB (B2 step 5) |
| "code from GitHub" failed | Run it again. Every time? The repository was made private: make a token (A3) and paste it at the first question |
| "download and unpack" failed | The link is not open for "Anyone with the link", or Google Drive says that the file was downloaded too often: upload it to Dropbox and use that link |
| "Models are missing or damaged" | The list names the part. Make the zip again (A4) |
| Another line of setup failed | Usually the internet. Run `bash setup_server.sh` again |
| Website: **error 1033** or 530 | The tunnel does not run. `status.sh`; tunnel PROBLEM: the token is wrong. Run the setup again and paste it anew (A2 step 3) |
| Website: **502 Bad gateway** | The tunnel runs, the app does not. `stop.sh`, `start.sh`. Still so: the URL in A2 step 4 is not `127.0.0.1:18080` |
| Website: Namecheap page or "domain not found" | The domain is not Active yet, or an old A or CNAME record is left (A1) |
| Google: **redirect_uri_mismatch** | The address in A6 step 4 must be letter for letter `https://neuroscanai.space/auth/google/callback` |
| Google: "access blocked" / only test users | A6 step 5: Publish app |
| No Google button | No client ID was given. Run the setup again |
| No emails | Look in spam. `grep email /opt/neuroscan/logs/api.log`: "Could not send" means that Brevo refused. Login and key from the SMTP tab? IP blocking off (A5 step 5)? Account approved? If port 587 is closed, run the setup again and give port `2525` |
| **Without email** (skipped or broken) | Broken: `bash /opt/neuroscan/app/deploy/email_off.sh`. Then, after each "Create account", run `last_email.sh` on the server and open the link it prints. Or let people sign in with Google |
| "Too many requests" | Wait 15 to 60 minutes, or use a phone's hotspot. For good: `nano /opt/neuroscan/app/.env`, `SHARED_NETWORK_FACTOR=10`, save, `stop.sh`, `start.sh` |
| Upload refused, over 95 MB | Cloudflare's free plan allows 100 MB. Use a smaller series or the .nii.gz files |
| 3D scans slow, status says "on the CPU" | `stop.sh`, `start.sh`. Still so: another server |
| Scan stays on "waiting" | The worker is stopped or busy with another scan. `status.sh` |
| Report says that fixed sentences were used | `tail -n 50 /opt/neuroscan/logs/ollama.log`; `stop.sh ollama worker`, `start.sh` |
| "Wrong passphrase" at restore | Nothing was changed. Try again |
| Restored the wrong backup | Restore the right one. The replaced data is still there as database `before_...` and folder `/opt/neuroscan/storage.before-...` |
| The whole server is gone | New server (B2, B3), then the last backup (D3). Meanwhile present with F |

---

## Part F. Plan B: Ayesha's laptop

It runs the same app at `https://localhost:8443`, without internet, server or domain. The visitors look at this one screen.

The day before, with internet:

1. In the repository folder: `git fetch origin`, `git switch m9-server`, `git pull`.
2. README, "First-time setup" steps 3 to 5, and "3D models on an NVIDIA graphics card". The laptop keeps its own `.env`: nothing in it
   changes for this branch.
3. `ollama list` shows `llama3.1:8b` and `nomic-embed-text`.
4. Create the demo account (the email is at http://localhost:8025) and analyse one 2D and one 3D demo case, with reports. Leave these
   results there: they can be shown even if nothing new can be analysed.
5. Copy the demo cases to the laptop. Charger, HDMI adapter, energy settings on "never sleep".

On the day, when the server fails: start Docker Desktop, then the API, the worker and the frontend as in the README, open
https://localhost:8443 and sign in. Its graphics card has 4 GB, so a scan takes longer than on the server and the two models take turns:
start a 3D scan, and show a finished result meanwhile.

The accounts of the server are not on this laptop. Do not restore the server's backup there.
