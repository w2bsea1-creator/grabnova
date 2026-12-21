# GrabNova sign-in (OAuth only)

The old email + OTP + password login is **deleted**. There is no sign-up form any
more: a visitor signs in with an account they already own, and GrabNova creates
the local profile silently on the first visit.

Supported providers: **Google, Instagram, TikTok, X (Twitter), Facebook, Reddit**.

Until a provider's keys are set it simply shows as "setup" on `/login`; the other
providers keep working. Nothing else needs to change in the code.

---

## 1. Environment variables (Vercel → Project → Settings → Environment Variables)

| Provider  | Client id / key                       | Secret                              |
|-----------|---------------------------------------|-------------------------------------|
| Google    | `GOOGLE_CLIENT_ID`                    | `GOOGLE_CLIENT_SECRET`              |
| Instagram | `INSTAGRAM_CLIENT_ID`                 | `INSTAGRAM_CLIENT_SECRET`           |
| TikTok    | `TIKTOK_CLIENT_KEY`                   | `TIKTOK_CLIENT_SECRET`              |
| X         | `TWITTER_CLIENT_ID`                    | `TWITTER_CLIENT_SECRET`             |
| Facebook  | `FACEBOOK_CLIENT_ID`                  | `FACEBOOK_CLIENT_SECRET`            |
| Reddit    | `REDDIT_CLIENT_ID`                    | `REDDIT_CLIENT_SECRET`              |

Optional:

| Variable                | Why |
|-------------------------|-----|
| `GN_PUBLIC_BASE_URL`    | Forces the redirect base (`https://grabnova.vercel.app`). Leave empty to use the request host. |
| `GN_SESSION_SECRET`     | Secret for the signed session cookie. Set it to any long random string so sessions survive a config change. |
| `INSTAGRAM_SCOPE`       | Defaults to `instagram_business_basic`. |

After editing variables, **redeploy** and open `/api/health` → `auth.providers`
to confirm which ones are live.

## 2. Redirect URIs to register at each provider

All of them must be exactly:

```
https://grabnova.vercel.app/auth/google/callback
https://grabnova.vercel.app/auth/instagram/callback
https://grabnova.vercel.app/auth/tiktok/callback
https://grabnova.vercel.app/auth/x/callback
https://grabnova.vercel.app/auth/facebook/callback
https://grabnova.vercel.app/auth/reddit/callback
```

`/api/auth/providers` prints the exact callback URL it expects for every provider,
so copy it from there if the domain ever changes.

### Google (5 minutes)
1. https://console.cloud.google.com/apis/credentials → *Create credentials* → *OAuth client ID* → **Web application**.
2. Authorised redirect URI: `https://grabnova.vercel.app/auth/google/callback`.
3. OAuth consent screen → External → add your own email as a test user (or publish).
4. Copy the client id + secret into Vercel.

### Facebook
1. https://developers.facebook.com/apps → *Create app* → **Consumer**.
2. Add product **Facebook Login** → Settings → Valid OAuth Redirect URIs: `https://grabnova.vercel.app/auth/facebook/callback`.
3. App settings → Basic → copy **App ID** (`FACEBOOK_CLIENT_ID`) and **App secret**.
4. While the app is in *Development mode* only admins/testers can log in; switch to Live for everyone.

### Instagram
Instagram login rides on the Instagram API:
1. https://developers.facebook.com/apps → your app → **Add product → Instagram**.
2. *Instagram → API setup with Instagram login* → add the redirect URI
   `https://grabnova.vercel.app/auth/instagram/callback`.
3. Copy the **Instagram App ID** → `INSTAGRAM_CLIENT_ID` and **Instagram App Secret** → `INSTAGRAM_CLIENT_SECRET`.
4. Note: Instagram only returns a profile for **professional (business/creator)** accounts; personal accounts get an error from Meta itself, not from GrabNova.

### TikTok
1. https://developers.tiktok.com/apps → *Create app* → add **Login Kit**.
2. Redirect URI: `https://grabnova.vercel.app/auth/tiktok/callback`, scope `user.info.basic`.
3. Copy **Client key** (`TIKTOK_CLIENT_KEY`) and **Client secret**.
4. TikTok only redirects to verified domains, so the domain of the redirect URI must be verified in the app settings.

### X (Twitter)
1. https://developer.x.com/en/portal/projects-and-apps → your app → *User authentication settings* → **Set up**.
2. Type of app: **Web App, Automated App or Bot**; callback URI: `https://grabnova.vercel.app/auth/x/callback`;
   website: `https://grabnova.vercel.app`.
3. Copy **OAuth 2.0 Client ID** (`TWITTER_CLIENT_ID`) and **Client Secret**.
   (GrabNova uses OAuth 2.0 with PKCE, which is what X requires for this flow.)

### Reddit
1. https://www.reddit.com/prefs/apps → *create another app* → type **web app**.
2. redirect uri: `https://grabnova.vercel.app/auth/reddit/callback`.
3. The string right under the app name is the client id (`REDDIT_CLIENT_ID`), the
   "secret" field is `REDDIT_CLIENT_SECRET`.

---

## 3. How a sign-in works now

```
/login                     → pick a provider
/auth/<provider>           → state + PKCE cookie, redirect to the provider
/auth/<provider>/callback  → verify state, exchange code, read profile
                           → uid = uuid5("grabnova:<provider>:<provider user id>")
                           → profile row created once, session cookie signed
/                          → signed in, cookie valid 30 days
```

* No password, no OTP, no username search — every account is the provider's own.
* The same provider account always maps to the same profile id, so signing in
  again from another device lands on the same profile.
* Sessions are a signed `gn_sess` cookie (HMAC-SHA256, HttpOnly, SameSite=Lax,
  Secure on https). Nothing about the provider token is stored.
* `/logout` (or the Log Out button on `/profile`) clears it.
* If `SUPABASE_SERVICE_KEY` is set, profiles live in the Supabase `profiles`
  table; if it is not set, nickname/avatar/bio are kept in the session cookie so
  the site still works.
