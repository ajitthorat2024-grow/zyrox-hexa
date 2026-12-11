# Demo Retail dataset: invented company, invented mail, one demo Gmail inbox

Local machine only (ENVIRONMENT=local). Everything here is invented data (ADR-0019). Nothing real is
written to the repo. Commands print counts and paths, never mail text, tokens or secrets.

## 1. Start the stack

```
make up
make migrate
```

## 2. Build the invented customers

```
uv run python -m scripts.seed_synthetic customers
```

Creates the `demo_customers` database and prints the path of the read-only reader's secret file.

## 3. Generate the invented mail and its labels

```
uv run python -m scripts.seed_synthetic generate
```

Writes `local-mail/synthetic/labels.jsonl` and `summary.json` (800 emails, default seed). The folder
`local-mail/` is ignored by git.

## 4. Google console prerequisite (once)

In the Google Cloud console, for the OAuth client the app already uses:

- On the consent screen, add the scope `gmail.insert` (the importer needs it; the running product
  stays on read-only).
- Allow the redirect `http://127.0.0.1:8765/callback`, or use a Desktop-app client.
- The demo account must already be listed as a test user.

The client id and secret come from the settings `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`
(the same ones the Gmail connector uses). Never paste them into a file in the repo or into chat.

## 5. Create the Demo Retail tenant and admin

```
uv run python -m scripts.seed_admin --tenant "Demo Retail"
```

## 6. Import the mail into the demo inbox

Set `SYNTHETIC_GMAIL_ADDRESS` in your shell (or pass `--address`). Try a small batch first:

```
uv run python -m scripts.seed_synthetic import-gmail --limit 100 --dry-run
uv run python -m scripts.seed_synthetic import-gmail --limit 100
```

A browser opens for Google sign-in; sign in as the demo account. The importer refuses any other
account. The refresh token is kept in the `.secrets` folder (file `synthetic-gmail-token`). Then run
the full import, which continues where the trial stopped:

```
uv run python -m scripts.seed_synthetic import-gmail
```

Progress is kept in `local-mail/synthetic/imported.json`. Warning: if you delete `imported.json`, the
next run imports every mail again and the inbox gets duplicate mail. A failed mail is not recorded,
so running again retries only those. If Google answers with a 5xx error after it already stored a mail, the retry can store that one message twice.

## 7. Connect Gmail in Connectors

Sign in to the dashboard as the Demo Retail admin, open Connectors, and connect the demo Gmail
account (read-only, draft only).

## 8. Run the worker

```
make worker
```

Wait until the mail is processed.

## 9. Load the labels and run the evaluation

```
uv run python -m scripts.seed_synthetic load-labels
uv run python -m scripts.classify_eval
```
