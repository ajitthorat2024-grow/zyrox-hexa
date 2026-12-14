# AI Ops: Prometheus, Grafana and the AI Health page

## Start
1. `python -m scripts.observability_setup` (once): adds `METRICS_TOKEN` and `GRAFANA_ADMIN_PASSWORD`
   to `.env` and writes `infra/local/prometheus/metrics_token` (git-ignored).
2. Restart the API and the worker (they read the token), then `docker compose up -d prometheus grafana`.
3. Prometheus: http://localhost:9090 (Status, Targets: `api` and `worker` should be UP).
   Grafana: http://localhost:3001, user `admin`, password from `.env`; open "MailDesk AI Ops".
4. Admins also see **AI Health** in the dashboard menu.

## Stop to free memory
`docker compose stop prometheus grafana` (about 120 MB). Nothing else depends on them.

## Suggested `C:\Users\<you>\.wslconfig` for a 32 GB laptop
Docker Desktop's WSL 2 VM currently gets half of the RAM (about 16 GB here) and keeps what it has
used. Cap it and let it give memory back:

```
[wsl2]
memory=8GB
processors=8
swap=2GB

[experimental]
autoMemoryReclaim=gradual
sparseVhd=true
```

Then run `wsl --shutdown` and restart Docker Desktop. 8 GB is plenty for Postgres, SeaweedFS,
Valkey, Greenmail, Mailpit, Prometheus and Grafana; Ollama runs on Windows, outside this VM, so
the cap does not touch the model.
