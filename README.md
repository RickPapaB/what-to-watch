# What to Watch

Monthly list of the best-rated series and movies available on our services in Israel
(Netflix, Disney+, Apple TV+, Prime Video, HBO Max, YES).

- `scripts/build.py` builds the catalogue (TMDB for availability, OMDb for IMDb / Metascore).
- `.github/workflows/refresh.yml` runs it daily; the full catalogue is rebuilt about every four weeks.
- `data/yes_*.json` hold the YES catalogue read from the TV menus.
- `docs/` is the iPhone web app (GitHub Pages); `docs/data/catalog.json` is its data.
- `data/yes_aliases.json` fixes YES titles that were misread from the menus (see `data/yes_unmatched.txt`).

## Make your own

[REPLICATE.md](REPLICATE.md) explains how to set up your own copy with your own accounts, in any country.

## The app

Open the GitHub Pages address in Safari, then Share → Add to Home Screen. Everyone who signs in shares
one "seen" and one "not interested" list; they are kept in a private Supabase database, not in this repo.

One-time setup:
1. Create a free project at supabase.com.
2. SQL Editor → paste `supabase/setup.sql` → Run.
3. Authentication → Sign In / Providers: turn off "Allow new users to sign up".
4. Authentication → Users → Add user → Create new user, once per person (email + password, auto-confirm).
5. Project Settings → API: put the Project URL and the anon public key into `docs/config.js`.
6. Repo Settings → Pages: deploy from branch `main`, folder `/docs`.

Rules: IMDb above 7.0 or Metascore above 70, at least 5,000 IMDb votes; drama, crime, mystery,
thriller, history/war only. This product uses the TMDB API but is not endorsed or certified by TMDB.
