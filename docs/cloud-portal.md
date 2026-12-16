# Deploy the team portal on Vercel

One Vercel project serves the portal, the Python API at `/api/studio` and a [background worker](cloud-worker.md). Use **Production** only. A new workspace starts with paid work off and no desktop history.

## Set up the project

1. Import the repository root into Vercel. Keep the build settings in `vercel.json` and choose a stable production domain. In Environment Variables, enable [access to system environment variables](https://vercel.com/docs/environment-variables/system-environment-variables). The API and daemon need `VERCEL_ENV` and `VERCEL_DEPLOYMENT_ID` to verify that they run the same production release.
2. Create a [Google OAuth web client](https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid). Add the exact HTTPS origin under **Authorized JavaScript origins**, without a path or trailing slash.
3. Provision PostgreSQL separately, even on Vercel Pro. Use Neon or a compatible provider. Give the application a dedicated database and a role that can create tables and read and write data.
4. Add these server variables to **Production** only. Mark the database URL and vault key [Sensitive](https://vercel.com/docs/environment-variables/sensitive-environment-variables). Keep both out of client code and source control.

| Variable | Value |
| --- | --- |
| `STUDIO_PORTAL_ORIGIN` | The same lowercase HTTPS origin registered with Google |
| `CLOUD_GOOGLE_CLIENT_ID` | The web client ID |
| `CLOUD_OWNER_EMAIL` | One verified Gmail or Google Workspace account |
| `CLOUD_VIEWERS` | Optional comma-separated list of other Gmail or Google Workspace accounts for read-only access |
| `DATABASE_URL` | TLS connection string. For [Neon](https://neon.com/docs/connect/connection-pooling), use the pooled URL with `sslmode=require&channel_binding=require`. Other providers must specify `sslmode` as `require`, `verify-ca` or `verify-full`. |
| `CLOUD_VAULT_KEY` | A random 32-byte key encoded as URL-safe base64. Back it up separately from PostgreSQL. |
| `CLOUD_API_MODEL` | An available OpenAI Responses API model supporting structured outputs and reasoning effort |
| `CLOUD_WORKERS` | Optional concurrent turns per daemon, 1 to 3, default 2 |

Generate the vault key once in a private terminal. Keep the same value across deployments.

```sh
openssl rand -base64 32 | tr '+/' '-_'
```

## First run

Deploy to production and sign in as the owner. **Worker offline** is expected on first launch. The worker starts at zero instances so that reviewing the portal alone won't keep the database awake around the clock. In **Settings**, save the OpenAI API key. Studio encrypts it before storage.

When ready to use hosting resources, [scale the daemon to one instance](cloud-worker.md). Wait for **Worker online**. Set a goal and a rolling 24-hour limit of one call for a trial. Confirm paid API use and select **Start workers**. Review **Activity** and select **Stop work** after the trial. Otherwise work can resume as the limit resets, even with your computer off. Costs vary by token usage.

Viewers can see the team and shared activity. Only the owner can send private messages or manage settings. Starting paid work and revealing or changing the key require a Google sign-in within the last five minutes.
