# Changelog

## 1.0.0 - 2026-12-23 - First public version

- Runs from a plain download: data now goes to `./tide-data` by default, with no machine-specific paths.
- Fixed road names showing as "nan" (or with a trailing ".0") in popups when a name or number was missing.
- Fixed the road stage crashing on a layer with no K or D factor column, or with no usable geometry.
- Missing K and D factors are now filled from the median per state and road class, even if several states share a layer.
- Counties with no matching population row (Connecticut) now use the state's people-per-worker ratio instead of a flat 2.1.
- An interrupted unzip of the road data is no longer reused as if complete, and a non-zip download is no longer cached.
- A failed tile build no longer overwrites the map you already had.
- Unknown state codes are rejected with a clear message.
- The page says when map data has not been built yet.
- Attributions are complete, linked and no longer hidden behind the control bar; better layout on phones.
- Added tests.
