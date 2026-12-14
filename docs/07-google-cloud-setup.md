# 07 Google Cloud setup: one OAuth client for sign-in and for Gmail

This sets up **one Google Cloud project and one OAuth client** that serves two jobs:

1. **Sign in with Google** on the dashboard (already built, switched off until the client exists).
2. **Connect a Gmail mailbox** for the M3 Gmail connector (built in M3).

Do this once, on the computer you develop on, signed in to the Google account that will own the
project. It takes about 30 minutes. Google renames console pages from time to time: match on the
*names in bold*, not on where things sit in the menu.

Never paste the client secret into a chat, an issue or a commit. It goes only into your local `.env`
file, which git ignores.

## Before you start: two decisions

**A. Which account owns the project?**

| You have | Choose audience | What it means |
| --- | --- | --- |
| A personal Gmail account only (no Google Workspace) | **External** | Anyone you add as a *test user* can sign in. Works today. |
| A Google Workspace organisation, and the project is created inside it | **Internal** | Only people in that Workspace can sign in. No test-user list, no warning screen, and refresh tokens do not expire after 7 days. |

If you are not sure, choose **External**. You can always make a second project later.

**B. Which mailbox do we connect for testing?** Make a **new Gmail account used only for testing**
(for example `zyrox.hexa.test@gmail.com`). Do not connect a real mailbox: the connector will label
mail and move its bookmark, and the Developer Guide says never to connect a personal mailbox.

## Part 1: the project

1. Open https://console.cloud.google.com and sign in.
2. Click the **project picker** at the top, then **New project**.
   - Project name: `zyrox-hexa-dev`
   - Organisation / location: leave as shown (this decides Internal vs External above).
   - Click **Create**, then select the project.
3. Write down the **Project ID** (shown on the project picker; it looks like `zyrox-hexa-dev-123456`).
   You need it in Part 4.
4. Open **APIs & Services → Library** and **Enable** each of these:
   - **Gmail API**
   - **Cloud Pub/Sub API**

   Pub/Sub usually asks you to link a **billing account**. Gmail push messages are tiny, and the volume
   in testing is far inside Google's free monthly allowance, but check the current price list on the
   Pub/Sub pricing page before you leave it running for a client. Sign-in by itself needs no API and
   no billing.

## Part 2: the consent screen

Open **Google Auth Platform** (search for it in the console search box). If it says "not configured
yet", click **Get started**.

1. **App information**
   - App name: the name shown on the Google consent screen is set by Ajit by hand in Google Cloud (it is not changed by code or docs).
   - User support email: your email.
2. **Audience**: choose **External** or **Internal** from decision A.
3. **Contact information**: your email.
4. Tick the agreement box, then **Create**.

Then, in the left menu:

5. **Branding** (optional for now): there is no logo (ADR-0027), so skip the logo field.
   Not needed for testing.
6. **Audience** (External only): the **Publishing status** stays **Testing**. Under **Test users**,
   click **Add users** and add:
   - the **test Gmail account** from decision B, and
   - **every person who will try Google sign-in** (your own Google address, for example).

   Maximum 100 test users. Anyone not on the list gets "Access blocked".
7. **Data Access** → **Add or remove scopes**. Add exactly these three, then **Update** and **Save**:

   | Scope | Why | Class |
   | --- | --- | --- |
   | `openid` | Sign in: proves who the person is | Non-sensitive |
   | `https://www.googleapis.com/auth/userinfo.email` | Sign in: the verified email address | Non-sensitive |
   | `https://www.googleapis.com/auth/gmail.readonly` | Gmail connector: read mail and set up push (`users.watch`). It never labels, marks, moves or sends (ADR-0012) | **Restricted** |

   If the scope list does not show them, paste the full scope URLs into the **Manually add scopes**
   box. Do **not** add `gmail.send`: replies go out through Amazon SES (Developer Guide 9.1), and
   adding a scope later forces every connected mailbox to approve again.

## Part 3: the OAuth client

In **Google Auth Platform → Clients**, click **Create client**.

1. **Application type:** `Web application`
2. **Name:** `zyrox-hexa-web`
3. **Authorized JavaScript origins:** leave empty. Both flows run on the server.
4. **Authorized redirect URIs:** add exactly these two. Copy them character for character: scheme,
   host, port and path must match, with no trailing slash.

   | Used for | Redirect URI |
   | --- | --- |
   | Sign in with Google (code exists; matches `PUBLIC_BASE_URL`) | `http://localhost:3000/api/v1/auth/google/callback` |
   | Connect a Gmail mailbox (built in M3) | `http://localhost:3000/api/v1/connectors/google/callback` |

   **Checked on 2026-12-04:** the first URI works end to end (password and authenticator sign-in,
   then Google sign-in, both written to `audit_events`). The second is not exercised until the
   Gmail connector exists (M3 PR 8); its path is the one that PR will use. A client registered with
   `http://127.0.0.1:8000/...` URIs fails with `redirect_uri_mismatch`: host, port and the `/api/v1`
   prefix must all match what is above.

   Google allows plain `http` only for `localhost`. Port 3000 is the dashboard: the dashboard's
   server passes `/api/*` on to the API (see `apps/dashboard/next.config.ts`), so Google, the
   browser and the cookies all see one address.

5. Click **Create**. Copy the **Client ID** and **Client secret**.

Put them in `.env` in the repository root (copy `.env.example` first if you have not):

```
GOOGLE_CLIENT_ID=<the client id, ends in .apps.googleusercontent.com>
GOOGLE_CLIENT_SECRET=<the client secret>
PUBLIC_BASE_URL=http://localhost:3000
```

Restart the API. The sign-in screen then shows **Continue with Google Workspace**
(`GET /api/v1/auth/providers` returns `{"google": true}`).

For sign-in to work, the Google address must already have a user here: Google only proves who
someone is. For your own test, create the admin with your Gmail address:
`.venv\Scripts\python.exe -m scripts.seed_admin --email you@gmail.com` (it asks for a password and
shows an authenticator QR code). The first Google sign-in links your Google account to that user
by email. Admins still need the authenticator code afterwards, even after Google sign-in.

## Part 4: push notifications (Pub/Sub). Needed only for "within a minute"

Gmail does not call us when mail arrives. It publishes a short note to a Pub/Sub topic, and Pub/Sub
calls a web address of ours. Without this, the connector still works but checks the mailbox by
polling (every 30 seconds in development), so you can **skip this part on day one** and add it when
the rest works.

1. Open **Pub/Sub → Topics → Create topic**. Topic ID: `gmail-inbound`. Leave the other options.
2. Open the topic, **Permissions** (or the **Info panel**) → **Add principal**:
   - New principals: `gmail-api-push@system.gserviceaccount.com`
   - Role: **Pub/Sub Publisher**

   This is Google's own account for Gmail push. Without it, `users.watch` fails.
3. Create a service account for Pub/Sub to sign its calls with: **IAM & Admin → Service Accounts →
   Create service account**, name `pubsub-push`. No project roles needed.
4. Open **Pub/Sub → Subscriptions → Create subscription**:
   - Subscription ID: `gmail-inbound-push`
   - Topic: `gmail-inbound`
   - Delivery type: **Push**
   - Endpoint URL: `https://<public-address>/hooks/gmail/pubsub`
   - **Enable authentication**, service account `pubsub-push@<project-id>.iam.gserviceaccount.com`,
     audience: the same endpoint URL
   - Acknowledgement deadline: **60** seconds
   - If the console says Pub/Sub cannot create tokens for that service account, grant
     **Service Account Token Creator** on `pubsub-push` to the Pub/Sub service agent it names, then
     retry.

   `<public-address>` has to be reachable from the internet over https. On a laptop use a tunnel,
   for example Cloudflare's `cloudflared tunnel --url http://localhost:8000`, which prints a
   `https://<random>.trycloudflare.com` address. A quick tunnel gets a new address each time it
   restarts, so the subscription must be edited each time. This is the main reason polling is the
   everyday development mode.
5. Add to `.env` (the names are used by the M3 code):

   ```
   GMAIL_PUBSUB_TOPIC=projects/<project-id>/topics/gmail-inbound
   GMAIL_PUBSUB_AUDIENCE=https://<public-address>/hooks/gmail/pubsub
   GMAIL_PUBSUB_SERVICE_ACCOUNT=pubsub-push@<project-id>.iam.gserviceaccount.com
   ```

## Part 5: connecting the test mailbox

The Gmail connector is built (M3 PR 8, ADR-0009). The Connectors screen button comes in M8, so for
now start the connection by hand:

1. Start the stack (`make up migrate`), the API, the dashboard and the **worker**
   (`.venv\Scripts\python.exe -m apps.worker`). The worker does the syncing.
2. Sign in as an **admin** at http://localhost:3000.
3. In the same browser open `http://localhost:3000/api/v1/connectors/google/start`.
4. Sign in as the **test Gmail account**. With an External app in Testing you will see
   "Google hasn't verified this app": click **Advanced → Go to (your app name) (unsafe)**. That is expected
   for your own test app.
5. Approve the access. You land on `/connectors?connected=gmail`. The worker then syncs mail from the
   last 2 days within a minute (it polls every minute; push, Part 4, only makes it faster).
6. Send a mail to the test account and watch it appear in the Inbox. To see the connection state:
   `select address, status, last_error from channel_accounts where type = 'gmail';`

The refresh token is kept in `.secrets/store` (git-ignored, local only); the database stores only a
path to it.

## What to expect, and the traps

- **External + Testing: reconnect every 7 days.** Google expires refresh tokens of apps in Testing
  after 7 days. The mailbox then shows "Reconnect needed". This is not a bug. Internal apps do not
  have this limit.
- **Changing scopes means everyone approves again.** Decide scopes now, and keep the list above.
- **Wrong redirect URI** is the usual first error: `Error 400: redirect_uri_mismatch`. Compare the
  URI shown in the error with the list in Part 3, exactly.
- **`access_type=offline` and `prompt=consent`:** the connector must send both, or Google issues no
  refresh token the second time. The code will, and the plan has a test for it.
- **Sign-in and the connector use different scopes on purpose.** Signing in asks only for `openid` and
  `email`. Connecting a mailbox asks for `gmail.readonly` separately, and the connector does not reuse
  the sign-in token.

## Before real clients: this is a business decision, not a setting

`gmail.readonly` is a **restricted** scope. Google requires apps that use restricted scopes with an
**External** audience to pass **verification**, and apps that store or process that data on a server
to pass an independent **security assessment** (CASA, run by Google-approved labs, with a fee and a
yearly renewal). Until then the app stays in *Testing*, limited to 100 named users. The Developer
Guide's remark that an Internal app "needs no public Google verification" is true only for mailboxes
in the **same Workspace organisation** as the project: it does not cover other companies' mailboxes.

Ways a client's mailbox can be connected without our own verification, to be investigated before M9:

| Route | How it works | Open question |
| --- | --- | --- |
| **Domain-wide delegation** | The client's Workspace admin authorises our service account and the `gmail.readonly` scope in their Admin Console. No per-user consent screen. | Whether Google still requires verification and an assessment of us for this route. I found conflicting discussion and no official statement. **Ask Google or a lawyer before relying on it.** |
| **Client creates the OAuth app in their own project** | Their app is Internal to their organisation, so no public verification. | Needs the client's admin to do cloud setup: heavy for small clients. |
| **IMAP/SMTP** with an app password | No Google review. | Google is retiring password-based access for many accounts; check current status. |
| **Pass verification and assessment ourselves** | The normal route for a public Gmail product. | Cost, weeks of lead time, and a security questionnaire. |

Because verification would cover everything on the project, consider a **second project and client
only for sign-in** before production. Sign-in needs only non-sensitive scopes and should not be held
up by the Gmail review. For development, one client for both, as set up above, is fine.

## Checklist

- [ ] Project `zyrox-hexa-dev` created; Project ID written down
- [ ] Gmail API and Cloud Pub/Sub API enabled
- [ ] Consent screen: app name set by Ajit by hand (MailDesk AI is the product name); audience chosen; test users added (External)
- [ ] Three scopes added: `openid`, `userinfo.email`, `gmail.readonly`
- [ ] Web client with the two redirect URIs; ID and secret saved in `.env` only
- [ ] Test Gmail account created and listed as a test user
- [ ] (Later) topic, permission for `gmail-api-push@system.gserviceaccount.com`, push subscription, tunnel
