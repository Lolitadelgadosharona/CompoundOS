# Run CompoundOS on a server

This is the only current deployment guide. `scripts/cloud.sh` does the work; it always
uses `docker-compose.yml`. Do not run plain `docker compose up` on a server: that reads
`compose.yaml`, the local development setup.

What runs: the web app, API, worker (daily net worth and alerts), database, one encrypted
backup a day, and Caddy, which provides HTTPS. Only Caddy accepts connections from outside.

## 1. What you need

- A server with Ubuntu 24.04, 2 CPUs, **4 GB memory** and 40 GB disk, with a fixed IP address.
  Building the web app can run out of memory on 2 GB.
- A domain. Add an `A` record that points to the server's IP address.
- In the provider's firewall, allow only TCP 22 (SSH, from your own IP if it is fixed),
  80 and 443. Turn on automatic server snapshots if offered.

## 2. Make the backup key on your Mac

```bash
brew install age
```
```bash
mkdir -p ~/.compoundos && age-keygen -o ~/.compoundos/backup-key.txt
```

It prints a public key that starts with `age1`. Only that goes to the server. Save a copy of
`backup-key.txt` in your password manager. **Without it, no backup can be opened.**

## 3. Install on the server

Sign in with SSH as a user with `sudo`, then install Docker from its official packages:
<https://docs.docker.com/engine/install/ubuntu/>. Then:

```bash
git clone --branch claude/v1-trunk https://github.com/Lolitadelgadosharona/CompoundOS.git
cd CompoundOS
scripts/cloud.sh setup
scripts/cloud.sh deploy
scripts/cloud.sh owner-key
```

- `setup` asks for the domain, the public backup key and whether you accept using Yahoo
  prices. It creates the database password and writes `.env`, readable only by you.
- `deploy` builds, starts everything and checks the public address.
- `owner-key` prints the key you sign in with, once. Save it in your password manager. Do
  not paste it into a chat or an AI tool.

Open `https://your-domain`, sign in, create the household profile, then publish the policy
and enter accounts. On `/automation`, turn on the daily net worth schedule.

## 4. Email alerts (optional)

Fill in the `COMPOUNDOS_SMTP_…` lines and `COMPOUNDOS_ALERT_EMAIL` in `.env` on the server
with an app password from your mail provider. Then run `scripts/cloud.sh deploy` and use
"Turn on Email alerts" and "Send a test" on `/goals`. Messages contain no amounts or holdings.
Some server providers block mail ports; if the test fails, ask them about port 587.

## 5. Update

```bash
git pull --ff-only && scripts/cloud.sh deploy
```

When the database has to change, `deploy` asks first, stops the app, makes a backup, and
only then updates. If it fails, the app stays stopped and the backup is there.

## 6. Backups

`scripts/cloud.sh status` shows the newest backup. Backups are kept for 7 days, 4 weeks and
12 months, but on the same server. Copy one to your Mac every week:

```bash
ssh USER@SERVER 'cd CompoundOS && scripts/cloud.sh latest-backup' > ~/.compoundos/backups/cloud-$(date +%Y%m%d).age
```

Test that it opens and restores into a temporary database on your Mac, which is then removed:

```bash
.venv/bin/python -m apps.cli restore-verify ~/.compoundos/backups/cloud-YYYYMMDD.age ~/.compoundos/backup-key.txt
```

## 7. Restore

On a **new, empty** server: do steps 1 and 3 but skip `owner-key`; the backup holds your
key. Then, from your Mac, send the decrypted backup straight into the database:

```bash
age --decrypt -i ~/.compoundos/backup-key.txt BACKUP.age | ssh USER@SERVER 'cd CompoundOS && scripts/cloud.sh restore'
```

`restore` refuses to run if the database already has a household.

## Not on the server yet

- **Fosun import.** Its keys are stored in the macOS Keychain, so it runs only on a Mac.
- **AI review.** It needs a DeepSeek key in `.env` (see `.env.example`).
