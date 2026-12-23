# Lorewick — brand assets

Logo: a wick flame above a bookmark ribbon (bookmark = lore).

In the wordmark the dot of the "i" is replaced by the flame mark, both in the app
(bundled "Lorewick Wordmark" font) and in the outlined logo/SVG assets.
The palette matches the app's dark theme: `#141319` / `#101014`,
gold `#d9a441` / `#e4b052`, parchment `#f4eddc`.

## Files

| File | Purpose |
| --- | --- |
| `lorewick-icon.svg` | Primary 512×512 icon, vector |
| `lorewick-icon-512.png` | GitHub organization avatar / 512 icon (PWA) |
| `lorewick-icon-192.png` | 192 icon (PWA / site) |
| `favicon.svg` | Simplified site favicon |
| `favicon-64.png` | Raster 64×64 favicon |
| `lorewick-logo.svg` / `.png` | Horizontal logo with wordmark and tagline (1200×400), SVG text converted to outlines |
| `lorewick-social.svg` / `.png` | 1280×640 cover for GitHub Social preview / Open Graph |

## Where to upload

- **GitHub → organization `lorewick`**: avatar — `lorewick-icon-512.png`.
- **GitHub Pages / site**: in `<head>` — `<link rel="icon" href="/favicon.svg">`;
  on the home page — `lorewick-logo.png` (or `.svg`).
- **GitHub repository**: in README — `![Lorewick](brand/lorewick-logo.png)`;
  Settings → General → Social preview — `lorewick-social.png`.
- **App (when rebranding)**: replace `web/favicon.svg`,
  `web/icons/icon-192.png`, `web/icons/icon-512.png`; title and manifest —
  to Lorewick.
