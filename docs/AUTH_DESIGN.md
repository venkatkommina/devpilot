# Design: GitHub sign-in and per-user data

**Status:** done (ADR-031, ADR-032). Production signs in with GitHub. Cleanup (E) removed the
access key and `key` mode, and added migration `0004`; what is said about them below is how the
change was made. There is no switching back to the key.
**Date:** 2026-12-12

## Summary

- People sign in with GitHub. The API runs the OAuth flow and sets an HTTP-only session cookie.
- The API moves to `devpilot-api.venkatbuilds.tech`, so the cookie is same-site with the UI.
- Conversations and runs belong to a user. Ingested public repositories stay shared.
- Only allowlisted GitHub accounts can sign in, unless `ALLOW_ANY_GITHUB_USER` opens sign-in to
  any account (section 14). Each has its own daily token budget and rate limit, under the
  existing global cap.
- The shared access key is removed once sign-in works in production.
- Hosting stays at $0.

Today everyone with the key sees all conversations and draws on one token budget.

## 1. API subdomain

`onrender.com` is on the Public Suffix List, so a cookie from the current API host is a
third-party cookie for the UI, which browsers increasingly block. `devpilot.venkatbuilds.tech` and
`devpilot-api.venkatbuilds.tech` share a registrable domain, so they are same-site.

Render terms, checked 2026-12-12:

- Free web services support custom domains with managed TLS.
- A Hobby workspace includes 2 custom domains, then $0.25 per domain per month. This needs 1. The
  UI's domain is on Vercel and doesn't count.
- DNS is a CNAME to the service's `onrender.com` name.
- The `onrender.com` address keeps working until disabled. Disable it after cut-over.
- Free services still spin down after 15 idle minutes. The UI calls the API as it loads, which
  wakes it before anyone clicks "Sign in".

`TRUSTED_PROXY_COUNT=3` was measured on the `onrender.com` host and must be measured again on the
new one.

## 2. Sign-in

A GitHub **OAuth App** that requests no scopes. It only identifies the person: GitHub ingestion
keeps using the server's `GITHUB_TOKEN`.

| Method | Path | Does |
|---|---|---|
| GET | `/api/v1/auth/github/login?next=/path` | Redirects to GitHub |
| GET | `/api/v1/auth/github/callback` | Creates the session, redirects to the UI |
| GET | `/api/v1/auth/me` | `{id, login}`, or 401 `/problems/not-signed-in` |
| POST | `/api/v1/auth/logout` | Deletes the session, 204 |

1. The UI's button is a normal link to `/auth/github/login`.
2. The API puts a random `state`, a PKCE verifier and `next` in a 10-minute HTTP-only cookie, and
   redirects to GitHub with `state` and the S256 challenge.
3. The callback compares `state` with the cookie, exchanges the code (client secret and verifier),
   reads `GET /user`, checks the allowlist (unless sign-in is open), creates or updates the user, and creates a new session.
4. The GitHub token is then discarded. It is never stored or logged.

- `redirect_uri` comes from the `PUBLIC_API_URL` setting, never from the `Host` header.
- `next` must be a relative path (starts with `/`, not `//` or `/\`), so it can't redirect
  elsewhere. The UI origin comes from `WEB_APP_URL`.
- Failures redirect to the UI with a fixed code: `not_allowed`, `expired` or `github_error`.
- The allowlist is `ALLOWED_GITHUB_IDS`, numeric user ids. A username can be renamed and then
  registered by someone else; an id can't. An empty list in `github` mode stops startup, unless
  `ALLOW_ANY_GITHUB_USER` is on (section 14).

The `CLAUDE.md` rule "only `api.github.com` is called" now has one exception: the token exchange
at `https://github.com/login/oauth/access_token` (fixed URL, redirects not followed).

## 3. Sessions

Cookie: `__Host-devpilot_session`; `Secure; HttpOnly; SameSite=Lax; Path=/`; no `Domain`, so only
the API host receives it. The `__Host-` prefix also stops other subdomains from setting or
overwriting it.

The value is 32 random bytes. The database stores only its SHA-256 hash, in
`sessions(id, user_id, token_hash unique, created_at, expires_at)`.

- **Expiry:** 7 days after sign-in (`SESSION_TTL_DAYS`), with no sliding renewal, so reads never
  write. Safari may cap a server-set cookie at 7 days when the API and UI resolve to unrelated
  networks, so a longer lifetime might not hold there anyway.
- **Logout:** deletes the row and clears the cookie.
- **Removal:** the allowlist is checked on every request, so removing an id cuts access at once
  (on Render, changing the variable restarts the service). With open sign-in there is no list to
  remove someone from; see section 14.
- **Cleanup:** expired rows are deleted at startup and at sign-in.
- **Streams:** a stream already open when a session ends keeps going until its run ends
  (120 s at most).

The auth check uses its own short database session. Services call `session.begin()` themselves,
and an event stream must not hold a connection. It adds one query per request, which makes the
suspected database region mismatch (PROJECT_STATUS) more worth fixing.

Outside production the cookie is `devpilot_session` without `Secure`, so it works over plain HTTP.
Locally both sides must use `localhost`: the UI's fallback API address, `127.0.0.1:8000`, is a
different site from `localhost:3000` and has to change.

## 4. CSRF, CORS and event streams

`SameSite=Lax` blocks other sites, but every `*.venkatbuilds.tech` page is same-site. So in
`github` mode each `POST` (and any future unsafe method) must also have:

1. an `Origin` header exactly matching an entry in `CORS_ALLOWED_ORIGINS` (missing is rejected);
2. the header `X-DevPilot-CSRF: 1`, which forces a preflight from any other origin.

Otherwise 403 `/problems/csrf-rejected`. This matters most for body-less requests such as cancel
and logout. `GET` requests must stay free of side effects; the OAuth callback is protected by
`state`.

CORS: `allow_credentials=True`, explicit origins (startup refuses `*`), explicit request headers
(`Content-Type`, `Idempotency-Key`, `Last-Event-ID`, `X-Request-ID`, `X-DevPilot-CSRF`, and
`X-DevPilot-Access-Key` while `key` mode exists). Vercel preview deployments are a different site,
so sign-in won't work on them.

The UI adds `credentials: "include"` to its one `fetch` wrapper, which already carries the event
streams, so `Last-Event-ID` resume is unchanged. A 401 on a stream already stops the retry loop.

## 5. Ownership

New: `users(id, github_id bigint unique, login, created_at, last_login_at)` and
`conversations.user_id`, indexed for the newest-first list. No email or avatar is stored.

Messages, runs, events and tool calls are owned through their conversation, with no second
`user_id` to drift. Every conversation and run query takes the current user. Someone else's id
returns **404**, the same as a missing one. That covers list, create, read, submit, read run,
cancel and events.

Repositories, snapshots and files are shared: they are public code, and sharing avoids ingesting
it twice. The catch is that allowed users can see which repositories others connected (not who
connected them, and not their questions).

The MCP server doesn't change. The agent already injects the repository and commit.

### Existing rows

In two steps, so rollback stays possible:

- **`0003`** (before cut-over): create `users` and `sessions`; add `conversations.user_id` as
  nullable. The current code keeps working. In `github` mode, rows without an owner are hidden.
- **`0004`** (after cut-over): assign ownerless conversations to the user whose GitHub id is
  `OWNER_GITHUB_ID` (you, after your first sign-in), then make the column `NOT NULL`. It fails
  without changing anything if rows remain and that user doesn't exist.

An older image can't start once the database has a newer revision (`start.sh` runs
`alembic upgrade head`). So roll back with `AUTH_MODE`, not by redeploying an old image.

## 6. Limits

| Limit | Setting | Value |
|---|---|---|
| All users, per UTC day | `DAILY_TOKEN_BUDGET` | 1,000,000 |
| One user, per UTC day | `USER_DAILY_TOKEN_BUDGET` | 500,000 (about 13–20 questions) |
| Active runs per user | `MAX_ACTIVE_RUNS_PER_USER` | 2 |
| Connect + ask per user, per minute | `RATE_LIMIT_PER_MINUTE` | 10 |
| `/auth/github/*` per IP, per minute | same setting, separate counter | 10 |

- `UNLIMITED_GITHUB_IDS` (numeric ids, default empty) exempts those users from both daily token
  budgets, for the operator while testing (ADR-035). The active-run cap and rate limit still apply.
- Over the user budget: 429 `/problems/user-budget-exhausted`. Over the global cap:
  `/problems/daily-budget-exhausted`, as now. Both send `Retry-After`.
- Over the run limit: 429 `/problems/too-many-active-runs`. The user row is locked while the run
  is inserted, so parallel requests can't slip past. This also bounds the known budget overshoot.
- Usage is summed from the user's runs. If conversations can ever be deleted, usage must move to
  its own table first.
- Rate limits stay in memory (ADR-027).
- At the global cap, model spend is about $0.14 a day with mostly input tokens, $0.50 at most.
- `render.yaml` still sets `DAILY_TOKEN_BUDGET` to 500000, and a blueprint sync writes that back
  over the dashboard. Change it there with milestone C.
- Ingestion costs no tokens but does use database storage. The allowlist is the control for now;
  with open sign-in it is the `INGEST_MAX_*` limits (section 14).

## 7. What replaces the access key

`AUTH_MODE` selects how requests are authenticated:

| Mode | Use |
|---|---|
| `none` | Local and tests only; no users, everything is visible. Refused in production. |
| `key` | Today's behaviour. Temporary, for rollout and rollback. |
| `github` | Sign-in. The access-key header is ignored, so a shared key can't bypass ownership. |

`none` keeps "clone and run" and the eval runner working without an OAuth app. `0004` will need a
built-in local user for it to own what it creates. At cleanup, `key`,
`DEVPILOT_ACCESS_KEY`, the access gate and the tab storage are deleted.

The `/auth` routes exist only in `github` mode. One UI build handles both `key` and `github`: a 401 `invalid-access-key` shows the key form, and a
401 `not-signed-in` shows the sign-in button. Switching modes is one environment variable.

There are no API tokens for scripts. Evals run locally in `none` mode. Production smoke tests are
done in the browser.

## 8. Testing without real GitHub

- respx mocks the token exchange and `GET /user`. The test client uses an `https://` base URL so
  `Secure` cookies are sent.
- Sign-in: success, missing or wrong `state`, not allowlisted, GitHub failure, unsafe `next`,
  cookie attributes.
- Sessions: expired, logged out and removed-from-allowlist all give 401.
- Open sign-in: an unlisted account gets in (with an empty list and with a list naming others),
  and its session ends when the setting is turned off.
- CSRF and CORS: missing `Origin`, a sibling subdomain, missing header, preflight with credentials.
- Isolation: user B gets 404 on every one of user A's conversation and run endpoints, and A's rows
  never appear in B's lists.
- Limits per user, the active-run lock under concurrent requests, and a stream with a cookie.
- Migrations against Postgres with existing rows: `0003`, `0004`, and downgrade.
- Frontend (Vitest): credentials and CSRF header sent, both 401 screens, sign out.

No fake-login endpoint. The real flow is checked by hand with a separate local OAuth app.

## 9. Rollout

1. **Domain**, still on the access key: add it, point the UI at it, measure the proxy count.
2. Deploy the API with `0003` and the new code, `AUTH_MODE=key`.
3. Deploy the UI. (API first: a credentialed request needs the API's new CORS header.)
4. Create the OAuth apps and enter the settings in Render.
5. Set `AUTH_MODE=github`. Sign in, check that a second account sees nothing of yours, and try a
   phone or Safari. To roll back, set `key` again. That shows every conversation, including ones
   made after cut-over, to key holders.
6. After a few stable days: deploy `0004`, remove `key` mode and its secret, disable the
   `onrender.com` address.

## 10. Steps only you can do

Type secrets straight into the dashboards or your local `.env`. Never paste them into chat.

1. **Supabase** (worth doing now, before the rest): DevPilot doesn't use the Data API, so turn it
   off (Integrations → Data API → Enable Data API, then Save). It was on when this was approved.
   On existing projects, tables in `public` can be reachable through it with the project's anon
   key, which would include today's conversations and the new `users` and `sessions` tables.
2. **Render** → `devpilot-api` → Settings → Custom Domains: add `devpilot-api.venkatbuilds.tech`.
   Check the workspace hasn't already used both included domains.
3. **DNS**: CNAME `devpilot-api` → `devpilot-api-qmc1.onrender.com`; no AAAA record. If the domain
   has CAA records, allow `letsencrypt.org` and `pki.goog`. On Cloudflare, use "DNS only".
4. **Vercel**: set `NEXT_PUBLIC_API_BASE_URL=https://devpilot-api.venkatbuilds.tech`, redeploy.
5. **GitHub** → Settings → Developer settings → OAuth Apps: create one for production and one for
   local use. Callbacks:
   - `https://devpilot-api.venkatbuilds.tech/api/v1/auth/github/callback`
   - `http://localhost:8000/api/v1/auth/github/callback`

   Turn **wildcard matching off** for the callback URL: an app with a single URL can have it on by
   default. Leave device flow off.
6. **Your numeric id**: open `https://api.github.com/users/<your-username>` and read `id`. Do the
   same for anyone else you allow.
7. **Render environment**: `GITHUB_OAUTH_CLIENT_ID`, `GITHUB_OAUTH_CLIENT_SECRET`,
   `ALLOWED_GITHUB_IDS`, `OWNER_GITHUB_ID`, `PUBLIC_API_URL`, `WEB_APP_URL`, and later
   `AUTH_MODE`. Add them by hand; don't rely on a blueprint sync to prompt for them. To let any
   GitHub account in, also `ALLOW_ANY_GITHUB_USER` (section 14).

## 11. Milestones

| # | Scope | Done when |
|---|---|---|
| A | Domain move (mostly your steps 2–4) | UI works against the new host; `/ready` is 200; the rate limit counts clients correctly |
| B | Sign-in and sessions (API): `0003`, auth endpoints, cookie, CSRF, CORS, `AUTH_MODE` | Sign-in, session and CSRF tests pass; `key` mode behaves as before |
| C | Ownership and limits (API) | Isolation and per-user limit tests pass; contract and schema docs updated |
| D | UI sign-in and cut-over | Both modes work in the UI; production is on `github`; a second account is isolated |
| E | Cleanup: `0004`, remove `key` mode, disable `onrender.com` | No access key left in code or hosting; ADRs and README updated |

A is small and independent. B, C and D are one session each. Don't enable `github` mode before C.

Recorded in `DECISIONS.md` as ADR-031 (sign-in and sessions) and ADR-032 (ownership and limits).

## 12. Alternatives considered

| Choice | Instead of | Why |
|---|---|---|
| API runs OAuth | Auth.js on Vercel, or Supabase Auth | The API owns the data and must check identity anyway; no second session system or vendor tie |
| Opaque session in Postgres | Signed cookie or JWT | Can be revoked; no signing key to manage |
| OAuth App | GitHub App | Identity is all we need. GitHub generally prefers GitHub Apps, which would matter for private repositories later |
| Custom subdomain | `SameSite=None` on `onrender.com` | Third-party cookies get blocked |
| Custom subdomain | Proxy the API through Vercel | Long event streams would hit function time limits (ADR-028) |
| `Origin` + custom header | Per-session CSRF token | Enough with exact origins and no state to sync; a token can be added later |
| Ids in an environment variable | Allowlist table | A handful of users, no admin UI |

## 13. Answers to the open questions

| Question | Decision |
|---|---|
| Hostname | `devpilot-api.venkatbuilds.tech` |
| Token budgets | 500,000 per user per day, 1,000,000 overall |
| Existing conversations | Assigned to the owner (`0004`) |
| Allowlist | Two accounts: the owner and one more |
| Shared repository list | Accepted |
| Local development | `AUTH_MODE=none`, no sign-in |
| GitHub host rule | `CLAUDE.md` amended for the token exchange |

## 14. Open sign-in (ADR-034)

`ALLOW_ANY_GITHUB_USER=true` lets any GitHub account sign in, so the live demo can be shared. It
is off by default and `AUTH_MODE=github` is still required; with `AUTH_MODE=none` it does nothing.

- **One rule, in `Settings.may_sign_in`:** the callback and the per-request session check both ask
  it, so they can't disagree. Open means `True` for every id; otherwise the id must be listed.
- **The list is ignored when sign-in is open**, whether empty or not, and it is still checked for
  numeric ids. It is not required then. Keeping it set makes closing the demo again a one-variable
  change (`ALLOW_ANY_GITHUB_USER=false`); that also ends every session of an unlisted account on
  its next request.
- **No way to remove one person while open.** Removing an id from a list has nothing to remove.
  To cut off an account, delete its `users` row in the database (sessions go with it; it can sign in
  again). A `BLOCKED_GITHUB_IDS` setting is the follow-up if that ever matters.
- **What a stranger can do** is what an allowlisted user can: connect any public repository, and
  ask questions within their own budget, rate limit and active-run cap. They see their own
  conversations only, and their own repositories plus a short trending list of repositories at
  least two different people connected in the last 30 days, with counts and no names (ADR-036;
  until then, the whole shared list).
- **What is stored about them:** the numeric GitHub id and login, nothing else; the GitHub token is
  discarded. No scopes are requested.
- **Cost:** see the limits in section 6. Suggested values for open sign-in are in ADR-034.
- **Storage:** snapshots are never deleted. Suggested `INGEST_MAX_*` values and the follow-up
  (a cap on new snapshots, or a total storage ceiling) are in ADR-034.

## Sources

- Render: [free instances](https://render.com/docs/free),
  [custom domains](https://render.com/docs/custom-domains), [pricing](https://render.com/pricing)
- GitHub: [authorizing OAuth apps](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps),
  [multiple redirect URIs](https://github.blog/changelog/2026-08-14-multiple-redirect-uris-and-token-refresh-for-oauth-apps/)
- Supabase: [securing the Data API](https://supabase.com/docs/guides/database/hardening-data-api)
- Safari's cookie cap is taken from secondary reports and was not tested.
