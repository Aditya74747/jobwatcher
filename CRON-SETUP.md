# Start runs from cron-job.org (optional)

By default, each GitHub run waits until 15 minutes after it started and then starts the next run. Its check takes about 6 minutes; the rest is waiting, which costs nothing. If you'd rather have runs end as soon as their check is done, let the free service [cron-job.org](https://cron-job.org) start a run every 15 minutes instead.

Setup takes about 10 minutes and has three parts: a GitHub token, a cron job, and a switch in the repository.

## 1. Create a GitHub token that can only start this workflow

1. On GitHub, click your profile picture → **Settings** → **Developer settings** (bottom of the left menu) → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
2. Fill in:
   - **Token name:** `jobwatcher cron`
   - **Expiration:** up to 1 year. You'll need to make a new token when it expires.
   - **Repository access:** **Only select repositories** → `Aditya74747/jobwatcher`
   - **Permissions → Repository permissions → Actions:** **Read and write**. Leave everything else as it is; "Metadata: Read" is added automatically.
3. Click **Generate token** and **copy it now**. GitHub shows it only once. Keep it private: it lets anyone who has it start runs of this workflow, but nothing else.

## 2. Create the cron job

1. Sign up at https://cron-job.org (free) and open **Dashboard** → **Create cronjob**.
2. **Common** tab:
   - **Title:** `jobwatcher`
   - **URL:** `https://api.github.com/repos/Aditya74747/jobwatcher/actions/workflows/watch.yml/dispatches`
   - **Execution schedule:** every **15 minutes**
3. **Advanced** tab:
   - **Request method:** `POST`
   - **Headers** (add four):

     | Key | Value |
     |---|---|
     | `Accept` | `application/vnd.github+json` |
     | `Authorization` | `Bearer YOUR_TOKEN` (paste the token from step 1) |
     | `X-GitHub-Api-Version` | `2022-11-28` |
     | `Content-Type` | `application/json` |

   - **Request body:** `{"ref":"main"}`
4. Click **Test run**. The response should be **204 No Content**, and a new run should appear on GitHub under **Actions**. If you get 401 or 403, the token or its permission is wrong; 404 means the URL has a typo.
5. Click **Create**.

## 3. Turn off the waiting step

On GitHub, go to the repository → **Settings** → **Secrets and variables** → **Actions** → **Variables** tab → **New repository variable**:

- **Name:** `USE_EXTERNAL_CRON`
- **Value:** `true`

From the next run on, runs end right after their check (about 6 minutes), and cron-job.org starts the next one every 15 minutes.

## Good to know

- **To go back to the waiting chain:** delete the `USE_EXTERNAL_CRON` variable (or set it to `false`), pause the cron job, and click **Run workflow** once.
- **Pausing:** the `PAUSED` file switch still works; runs started by cron-job.org then do nothing.
- **If cron-job.org stops:** for example after the token expires, no new runs start until you renew the token or switch back to the chain. cron-job.org can email you when a job keeps failing; turn that on under **Notifications**.
- **No overlap:** if a run is still going when the next one is due, GitHub queues the new one until the first finishes.
