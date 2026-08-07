# PR Review Agent

An LLM-powered GitHub App that automatically reviews every pull request across your entire GitHub account. Install once — it covers all current and future repos with zero per-repo setup.

Reviews appear as a single PR comment (updated in-place on each push) within ~30–45 seconds of opening or updating a PR.

---

## How It Works

```mermaid
flowchart TD
    A(["PR opened / synchronize / reopened"]) --> B

    subgraph webhook ["⚡ /api/webhook — Vercel Python Function"]
        B["1. Verify HMAC-SHA256\nwebhook signature"]
        B --> C["2. Enqueue payload\nvia Upstash QStash"]
        C --> D["3. Return 200 immediately\n(always under GitHub's 10s window)"]
    end

    D -- "QStash delivers the job\n(with its own retries)" --> E

    subgraph process ["/api/process — Vercel Python Function (maxDuration: 60s)"]
        E["4. Verify QStash signature"]
        E --> F["5. Mint GitHub installation token\n(JWT → access token, cached 55 min)"]
        F --> G["6. Fetch PR diff + metadata"]
        G --> H["7. Review diff with GPT\n(single-pass or chunked for large diffs)"]
        H --> I["8. Post or update a single PR comment\n(idempotent via hidden marker)"]
    end

    style webhook fill:#1a1a2e,stroke:#4f8ef7,color:#e0e0e0
    style process fill:#1a2e1a,stroke:#4caf50,color:#e0e0e0
```

The two-endpoint design exists because GitHub requires a response within 10 seconds and gives **no automatic retry on timeout**. The webhook acks instantly; all the heavy lifting happens in the process worker triggered by QStash.

---

## Prerequisites

| Requirement | Notes |
|---|---|
| GitHub account | Where the App will be registered and installed |
| [Vercel](https://vercel.com) account | Free Hobby tier is sufficient |
| [Upstash](https://upstash.com) account | Free tier QStash, no credit card needed |
| OpenAI API key | Billed per token; costs are very low with `gpt-5.4-mini` |

---

## Setup

### Step 1 — Register a GitHub App

1. Go to **GitHub Settings → Developer settings → GitHub Apps → New GitHub App**.
2. Fill in:
   - **GitHub App name**: anything (e.g. `my-pr-reviewer`)
   - **Homepage URL**: your repo URL or any valid URL
   - **Webhook URL**: set a placeholder for now (e.g. `https://example.com`) — you'll update this after deploying to Vercel
   - **Webhook secret**: generate a strong random string and save it → `GH_WEBHOOK_SECRET`
3. Under **Permissions**, set:
   - **Repository → Pull requests**: Read & write
   - **Repository → Contents**: Read-only
4. Under **Subscribe to events**, check: **Pull request**
5. Click **Create GitHub App**.
6. On the app's settings page:
   - Note the **App ID** → `GH_APP_ID`
   - Scroll to **Private keys** → **Generate a private key** (downloads a `.pem` file) → `GH_PRIVATE_KEY`
7. **Do not install the app yet** — wait until the webhook URL is live (Step 4).

---

### Step 2 — Set Up Upstash QStash

1. Create a free account at [upstash.com](https://upstash.com).
2. Go to the **QStash** tab.
3. Copy:
   - **QSTASH_TOKEN** (used by `/api/webhook` to enqueue jobs)
   - **QSTASH_CURRENT_SIGNING_KEY** (used by `/api/process` to verify incoming jobs)

---

### Step 3 — Configure the Project

Clone this repo and create a `.env` file from the example:

```bash
git clone https://github.com/your-username/pr-review-agent.git
cd pr-review-agent
cp .env.example .env
```

Fill in all six variables in `.env`:

```env
GH_APP_ID=123456
GH_PRIVATE_KEY=-----BEGIN RSA PRIVATE KEY-----\n...\n-----END RSA PRIVATE KEY-----
GH_WEBHOOK_SECRET=your-webhook-secret
QSTASH_TOKEN=your-qstash-token
QSTASH_CURRENT_SIGNING_KEY=your-qstash-signing-key
OPENAI_API_KEY=sk-...
```

> **Note on `GH_PRIVATE_KEY`:** Paste the full contents of the downloaded `.pem` file. If your environment doesn't preserve literal newlines, replace each newline with `\n` — the app handles both formats automatically.

---

### Step 4 — Deploy to Vercel

1. Push this repo to GitHub (the `.env` file is gitignored — never commit it).
2. Go to [vercel.com](https://vercel.com) → **Add New Project** → import your repo.
3. In the Vercel project settings under **Environment Variables**, add all six vars from your `.env`.
4. Deploy. Note the public URL (e.g. `https://pr-review-agent-abc123.vercel.app`).
5. Go back to your GitHub App settings and update the **Webhook URL** to:
   ```
   https://<your-vercel-url>/api/webhook
   ```
6. In the Upstash QStash console, ensure requests are configured to be forwarded to:
   ```
   https://<your-vercel-url>/api/process
   ```

---

### Step 5 — Install the GitHub App

1. In your GitHub App settings, click **Install App**.
2. Choose your account and select **All repositories**.
3. Approve the installation.

That's it. Open any PR on any repo and a review comment will appear within ~30–45 seconds.

---

## Environment Variables Reference

| Variable | Description |
|---|---|
| `GH_APP_ID` | Numeric ID of your registered GitHub App |
| `GH_PRIVATE_KEY` | Full RSA private key (`.pem` contents) for JWT signing |
| `GH_WEBHOOK_SECRET` | Secret used to verify incoming GitHub webhook signatures |
| `QSTASH_TOKEN` | Upstash QStash token for enqueuing jobs from `/api/webhook` |
| `QSTASH_CURRENT_SIGNING_KEY` | Upstash signing key for verifying jobs in `/api/process` |
| `OPENAI_API_KEY` | OpenAI API key for generating reviews |

---

## Review Format

Each review comment follows this structure:

```markdown
## Summary
Brief overview of the changes.

## Issues Found
Bugs, security vulnerabilities, edge cases, or breaking changes.

## Suggestions
Code quality, readability, or performance improvements.

## Verdict
**APPROVE** / **NEEDS_REVISION** / **COMMENT** — with a short justification.

---
*Automated review generated by PR-Review Agent (gpt-4o-mini)*
```

The comment body includes a hidden HTML marker so that re-runs on `synchronize` events edit the **same comment** instead of creating duplicates.

---

## Large Diff Handling

- **Diffs ≤ 150k characters**: reviewed in a single OpenAI call.
- **Diffs > 150k characters**: split per-file, each chunk reviewed separately, then a final synthesis pass produces the unified comment.

---

## File Structure

```
pr-review-agent/
├── README.md
├── PRD.md
├── TASKLIST.md
├── requirements.txt          # PyJWT, cryptography, requests, openai, qstash
├── vercel.json               # maxDuration: 60 for /api/process
├── .env.example
└── api/
    ├── webhook.py            # Fast ack: verify signature, enqueue, return 200
    ├── process.py            # Worker: verify QStash sig, run full review pipeline
    ├── auth.py               # JWT signing + installation token exchange (+ cache)
    ├── github_client.py      # Diff fetch, PR meta, comment find/post/patch
    └── reviewer.py           # Prompt building, chunking, OpenAI call
```

---

## Security Notes

- No PR content is stored persistently — everything is processed in-memory per invocation.
- Installation tokens are short-lived (~1 hr) and never written to disk or logs.
- All secrets live exclusively in Vercel environment variables.
- Webhook signature verification is enforced before any payload is processed.
- `/api/process` additionally verifies the QStash signature, so it only accepts jobs that genuinely came from the queue.
