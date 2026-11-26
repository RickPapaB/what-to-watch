# What to Watch

Monthly list of the best-rated series and movies available on our services in Israel
(Netflix, Disney+, Apple TV+, Prime Video, HBO Max, YES).

- `scripts/build.py` builds the catalogue (TMDB for availability, OMDb for IMDb / Metascore).
- `.github/workflows/refresh.yml` runs it daily; the full catalogue is rebuilt about every four weeks.
- `data/yes_*.json` hold the YES catalogue read from the TV menus.
- `docs/` is the iPhone web app (GitHub Pages); `docs/data/catalog.json` is its data.

Rules: IMDb above 7.0 or Metascore above 70, at least 5,000 IMDb votes; drama, crime, mystery,
thriller, history/war only. This product uses the TMDB API but is not endorsed or certified by TMDB.
