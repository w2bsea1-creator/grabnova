# GrabNova sign-in (OAuth only)

The old email + OTP + password login is **deleted**. There is no sign-up form any
more: a visitor signs in with an account they already own, and GrabNova creates
the local profile silently on the first visit.

Supported provider: **Google only** (`/auth/google`).

Instagram, TikTok, X, Facebook and Reddit were removed because their developer
portals would not hand out working client credentials (Facebook wanted a phone /
credit-card verified developer account, Reddit answered "Max clients have been
reached", TikTok wants a verified domain). Nothing was kept dormant: the buttons,
icons, provider table entries and the authorise/token branches are all gone, and
`/auth/<removed provider>` simply redirects to `/login` with
"Unknown sign-in provider". Section 4 explains how to put one back.

---

## 1. Environment variables (Vercel → Project → Settings → Environment Variables)

| Provider | Client id          | Secret                 |
|----------|--------------------|------------------------|
| Google   | `GOOGLE_CLIENT_ID` | `GOOGLE_CLIENT_SECRET` |

Optional:

| Variable             | Why |
|----------------------|-----|
| `GN_PUBLIC_BASE_URL` | Forces the redirect base (`https://grabnova.vercel.app`). Leave empty to use the request host. |
| `GN_SESSION_SECRET`  | Secret for the signed session cookie. Set it to any long random string so sessions survive a config change. |
| `GN_ALLOW_GUESTS`    | `1` keeps downloads open to everyone even though sign-in is configured. Emergency switch — no deploy needed. |

After editing variables, **redeploy** and open `/api/health` → `auth.providers`
to confirm the provider is live.

## 2. Redirect URI to register at Google

Must be exactly:

```
https://grabnova.vercel.app/auth/google/callback
```

`/api/auth/providers` prints the exact callback URL it expects, so copy it from
there if the domain ever changes.

### Google (5 minutes)
1. https://console.cloud.google.com/apis/credentials → *Create credentials* → *OAuth client ID* → **Web application**.
2. Authorised redirect URI: `https://grabnova.vercel.app/auth/google/callback`.
3. OAuth consent screen → External → add your own email as a test user (or publish).
4. Copy the client id + secret into Vercel, then redeploy.

---

## 3. How a sign-in works now

```
/login                     → Google button
/auth/google               → state cookie, redirect to accounts.google.com
/auth/google/callback      → verify state, exchange code, read userinfo
                           → uid = uuid5("grabnova:google:<sub>")
                           → profile row created once, session cookie signed
/                          → signed in, cookie valid 30 days
```

* No password, no OTP, no username search — the account is Google's own.
* The same Google account always maps to the same profile id, so signing in
  again from another device lands on the same profile.
* Sessions are a signed `gn_sess` cookie (HMAC-SHA256, HttpOnly, SameSite=Lax,
  Secure on https). Nothing about the provider token is stored.
* `/logout` (or the Log Out button on `/profile`) clears it.
* If `SUPABASE_SERVICE_KEY` is set, profiles live in the Supabase `profiles`
  table; if it is not set, nickname/avatar/bio are kept in the session cookie so
  the site still works.

---

## 4. Bringing a provider back

Everything hangs off one table, so a provider needs four small edits:

1. `OAUTH_PROVIDERS` entry in `app.py` (labels + the two env var names + scope).
2. Its id in `PROVIDER_ORDER`.
3. One branch in `_authorize_url()` and one in `_oauth_identity()`.
4. A `.provider-btn` link in `templates/login.html` with
   `data-provider="<id>"` and `href="/auth/<id>"`.

The console notes from when these were wired up, kept for the day the portals
cooperate:

| Provider | Console | Redirect URI | Notes |
|----------|---------|--------------|-------|
| Facebook | https://developers.facebook.com/apps → *Create app* → add **Facebook Login** → Settings | `/auth/facebook/callback` | `FACEBOOK_CLIENT_ID` = App ID, `FACEBOOK_CLIENT_SECRET` = App secret. Development mode only lets admins/testers in; go Live for everyone. Needs a phone-verified developer account. |
| Instagram | same Meta app → **Add product → Instagram** → *API setup with Instagram login* | `/auth/instagram/callback` | Separate **Instagram App ID/Secret** (`INSTAGRAM_CLIENT_ID`/`_SECRET`). Only **professional (business/creator)** accounts return a profile. Scope `instagram_business_basic`. |
| TikTok | https://developers.tiktok.com/apps → add **Login Kit** | `/auth/tiktok/callback` | `TIKTOK_CLIENT_KEY`/`TIKTOK_CLIENT_SECRET`, scope `user.info.basic`. The redirect domain must be verified inside the app. |
| X | https://developer.x.com → app → *User authentication settings* | `/auth/x/callback` | Type **Web App, Automated App or Bot**, `TWITTER_CLIENT_ID`/`TWITTER_CLIENT_SECRET`. OAuth 2.0 + PKCE S256, token exchange uses Basic auth. |
| Reddit | https://www.reddit.com/prefs/apps → type **web app** | `/auth/reddit/callback` | `REDDIT_CLIENT_ID` is the short string under the app name, `REDDIT_CLIENT_SECRET` the "secret" field. Basic auth on the token call, `duration=permanent`, scope `identity`. |
