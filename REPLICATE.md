# Make your own What to Watch

This guide sets up your own copy of the What to Watch app with your own accounts. The example is someone in
the **United States**; any other country works the same way.

**What you end up with:** a phone app (a web page you add to your home screen) that lists the best-rated
series, movies and kids' titles on the streaming services you choose. Ratings update every day. You and the
people you invite share one "Seen" list and one "Not interested" list.

**Cost:** nothing. Every service used here has a free tier that is enough.

**Time:** about an hour of setup. If you use a free OMDb key, the ratings then take 2–3 days to fill in
(step 9 explains why).

> **Tip:** if you use Claude Code, you can attach your copy of the repository and hand it this file: "Follow
> REPLICATE.md to set this up for me in the US with Netflix, Hulu and Max." It can do steps 3, 4 and 9 for you.
> You still need to create the accounts, keys and settings yourself (steps 1, 2 and 5–8).

---

## How it fits together

| Part | What it does | Where it runs |
| --- | --- | --- |
| Daily build (`scripts/build.py`) | Finds titles on your services (TMDB), looks up IMDb ratings and Metascores (OMDb), and writes `docs/data/catalog.json` | GitHub Actions, every day |
| The app (`docs/`) | Shows the catalogue, with filters and the Seen / Not interested buttons | GitHub Pages |
| Shared lists | Stores who marked what, plus the logins | Supabase (private database) |

The repository is public, so it never holds your lists or passwords. Only the catalogue and the app code
live there.

---

## 1. Create the accounts

| Account | Sign up at | What you need from it |
| --- | --- | --- |
| GitHub | github.com | Hosts the code, runs the daily build, serves the app |
| TMDB | themoviedb.org | An **API Read Access Token**: Settings → API → request a key (personal use) → copy the long *API Read Access Token*, not the short *API Key* |
| OMDb | omdbapi.com/apikey.aspx | An **API key**. Free is 1,000 lookups a day; the $1/month Patreon tier allows 100,000 and fills all ratings on the first day |
| Supabase | supabase.com | Free project for the shared lists (step 5) |

Keep the TMDB token and the OMDb key somewhere safe. You'll paste them into GitHub in step 2.

## 2. Copy the repository and add your keys

1. Open https://github.com/RickPapaB/what-to-watch and click **Fork** → **Create fork**. Your copy is public,
   which is fine: no personal data goes in it.
2. In your fork, go to **Settings → Secrets and variables → Actions → New repository secret** and add two
   secrets:
   - `TMDB_TOKEN`: the TMDB API Read Access Token
   - `OMDB_KEY`: the OMDb API key
3. Go to the **Actions** tab. GitHub switches workflows off in new forks, so click **I understand my workflows,
   go ahead and enable them**. If "Refresh catalogue" shows as disabled, open it and click **Enable workflow**.

## 3. Set your country and services

The settings are in a few places in the code. You can edit each file on github.com: open it, click the pencil
icon, change it, then **Commit changes**.

### `scripts/build.py`

Change the country, remove the UK stand-in for Disney+ (the US has its own Disney+ data), and list your
services:

```python
REGION = "US"
# Services missing from TMDB's data for your country: use a nearby catalogue as an approximation.
PROXY_REGION = {}

# Your services, matched against TMDB's provider names for your country.
SERVICES = {
    "Netflix": [r"^netflix$"],
    "Hulu": [r"^hulu$"],
    "Max": [r"^hbo max$", r"^max$"],
    "Prime Video": [r"^amazon prime video$"],
    "Disney+": [r"^disney plus$", r"^disney\+$"],
    "Apple TV+": [r"^apple tv\+?$", r"^apple tv plus$"],
    "Peacock": [r"^peacock"],
    "Paramount+": [r"^paramount\+", r"^paramount plus"],
}
```

- Keep only the services you subscribe to. The names on the left are what the app shows.
- The patterns on the right are matched against TMDB's provider names, in lower case.
- If a service isn't found, the build log says `WARNING: not found in TMDB ... provider list` and prints every
  provider name TMDB has for your country. Copy the right name into the pattern.

In the same file, the line `missing = [s for s in SERVICES if s not in found and s != "YES"]` can stay as it
is. "YES" is the Israeli TV provider used in the original. It has no effect once it isn't in `SERVICES`.

The rating and genre rules are also in `build.py` if you want to change them. `MOVIE_IN` and `TV_IN` are the
genres kept. The thresholds are near the end of `main()`: IMDb above 7.0 or Metascore above 70, and at least
5,000 votes.

### `docs/app.js`

Near the top, make the service buttons match the names you used in `build.py`. The colour only sets the dot
next to each name.

```js
const SERVICES = [
  ["Netflix", "#e50914"], ["Hulu", "#1ce783"], ["Max", "#7b3fe4"], ["Prime Video", "#00a8e1"],
  ["Disney+", "#2b5cff"], ["Apple TV+", "#8e8e93"], ["Peacock", "#f5b700"], ["Paramount+", "#0064ff"],
];
```

### `docs/index.html`

These are optional text fixes so the app doesn't mention Israel:

- Delete the line `<label class="toggle"><input type="checkbox" id="f-norental"> Hide YES rentals</label>`.
- Delete the line that starts `<p class="muted">Disney+ availability is taken from the UK catalogue`.
- In the Language list, change `<option value="he">Hebrew</option>` to another language if you like, for
  example `<option value="es">Spanish</option>`.

### Remove the Israeli YES data

YES titles were read from Israeli TV menus. To leave them out, replace the contents of both
`data/yes_series.json` and `data/yes_movies.json` with just:

```json
[]
```

Leave the other files in `data/` alone. The build replaces the Israeli availability on its first full run.
Its rating cache (`omdb_cache.json`) is reused, which saves most of your OMDb lookups.

## 4. Build your catalogue

1. Go to **Actions → Refresh catalogue → Run workflow**, tick **Rebuild the full catalogue now**, and click
   **Run workflow**.
2. The run takes about 5–15 minutes. When it turns green, click it → **refresh** → **Build catalogue** to see
   the log. Check:
   - `TMDB providers ... matched:` lists every one of your services.
   - `Output: {... 'counts': {'series': ..., 'movies': ..., 'kids': ...}}` shows a few hundred titles in each.
   - `ratings_pending` is 0. If you use a free OMDb key it may not be yet; see step 9.
3. If the run fails with `Missing TMDB_TOKEN or OMDB_KEY secret`, check the secret names in step 2. They must
   be exactly `TMDB_TOKEN` and `OMDB_KEY`.

## 5. Create the database for the shared lists

1. At supabase.com, click **New project**. Name it `what-to-watch`, generate a database password (you won't
   need it again), and pick a region near you, for example **East US**. Wait a minute or two while it's
   created.
2. **Create the table.** Use one of these two ways:
   - **SQL Editor:** click **New query**, paste the whole of `supabase/setup.sql` from your fork, and click
     **Run**. Confirm if it warns about a destructive operation. You should see "Success. No rows returned".
     If it says "Only SELECT queries allowed", the editor is in read-only mode, often because the query ran from
     the Assistant panel. Use the other way instead.
   - **Table Editor:**
     1. Click **New table** and name it `marks`. Leave **Enable Row Level Security** ticked.
     2. Change `id` to type **text** (turn off *Is Identity*) and keep it as the primary key.
     3. Rename `created_at` to `updated_at`.
     4. Add three **text** columns: `status`, `title`, `marked_by`.
     5. Click **Save**.
     6. Then go to **Authentication → Policies**, find `marks`, and click **Create policy**. Name it
        `signed-in users`, set the command to **ALL** and the role to **authenticated**, and put `true` in
        USING and WITH CHECK. Click **Save**.
3. **Turn off public sign-ups:** **Authentication → Sign In / Providers** → switch **Allow new users to sign
   up** off → **Save**.
4. **Create a login for each person:** **Authentication → Users → Add user → Create new user**. Enter their
   email and a password, and tick **Auto Confirm User**.
5. **Get the two values the app needs:** **Project Settings → API Keys** (or **Data API**):
   - the **Project URL**, like `https://abcdefgh.supabase.co`
   - the **Publishable key** (`sb_publishable_…`) or, under *Legacy API keys*, the **anon public** key
     (`eyJ…`)

   ⚠️ Never put the **secret** (`sb_secret_…`) or **service_role** key in the app or share it. It has full
   control of the database. If one leaks, delete it under API Keys.

## 6. Connect the app to the database

Edit `docs/config.js` in your fork:

```js
window.WTW_CONFIG = {
  supabaseUrl: "https://YOUR-PROJECT.supabase.co",
  supabaseAnonKey: "sb_publishable_YOUR_KEY",
};
```

The publishable / anon key is designed to be public. The database only lets signed-in users in.

## 7. Publish the app

1. In your fork, open **Settings → Pages**. On a phone, Settings is hidden, so use a computer or go straight
   to `https://github.com/YOUR-NAME/what-to-watch/settings/pages`.
2. Under **Build and deployment**, set **Source** to **Deploy from a branch**, set **Branch** to **main**, and
   choose the **/docs** folder. Click **Save**.
3. After about a minute the app is at **`https://YOUR-NAME.github.io/what-to-watch/`**. The Actions tab shows a
   green "pages build and deployment" run when it's ready.

## 8. Install it and test

1. Open the app address in a browser on a computer and sign in. Tap **Seen** on any title, refresh the page,
   and check it's still on the **Seen** tab. Then tap **Not seen** to undo it.
2. On each phone, open the address and add it to the home screen:
   - **iPhone (Safari or Chrome):** Share icon → **Add to Home Screen**. Chrome needs iOS 16.4 or later.
   - **Android (Chrome):** ⋮ menu → **Add to Home screen** or **Install app**.
3. Open it from the new **Watch** icon and sign in. The home-screen app needs its own sign-in, once.

## 9. Day to day

- **The daily build** runs every morning at 03:17 UTC. It fills in ratings, and re-checks what each service
  carries about every four weeks. You don't need to do anything. To force a full refresh, run it by hand as in
  step 4.
- **With a free OMDb key (1,000 lookups a day)**, the first catalogue needs a few days of ratings. Titles appear
  as their ratings arrive, and `ratings_pending` in the log counts down to 0. Rated titles are re-checked
  every 60 days, which stays within the free limit.
- **To add a person,** create them a login in Supabase (step 5.4). Everyone signed in shares the same lists.
- **To change services or rules,** edit the files from step 3 and run a full refresh.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| A service has no titles | Its TMDB name didn't match. Read the `All provider names` line in the build log and fix the pattern in `SERVICES`. |
| Sign-in says "Wrong email or password" | Check the user exists in Supabase → Authentication → Users and is confirmed. Reset the password there if needed. |
| Signed in, but marks don't stick | The `marks` policy is missing or not for **authenticated** (step 5.2). |
| App says it isn't connected to its database | `docs/config.js` is still empty or has a typo (step 6). |
| The app address shows "404" | Pages isn't on, or is set to the wrong folder. It must be `main` and `/docs` (step 7). |
| Build log says `OMDb stopped: Request limit reached!` | Normal with a free key. It carries on the next day. |
| No daily runs in the Actions tab | Workflows are still disabled in the fork (step 2.3). GitHub also pauses scheduled runs after 60 days with no repository activity; click **Enable workflow** to restart them. |

This product uses the TMDB API but is not endorsed or certified by TMDB. Ratings come from IMDb and
Metacritic via OMDb.
