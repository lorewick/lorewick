# Lorewick design system

This document records the visual and accessibility standards of the application.
The single source of truth for colors is `web/css/style.css`; the test
`tests/test_design.py` and the browser audit `scripts/ui_audit.mjs` verify that
changes do not break the standards.

## Principles

1. **Zero-dependency and a native stack.** Vanilla CSS/ESM, system fonts,
   no CDN and no build step. Everything added for checks is dev tooling only.
2. **Tokens, not random values.** Components use the variables
   `--bg`, `--panel`, `--text`, `--accent`, etc. Raw hex/rgb colors are
   allowed only in theme and palette declaration blocks.
3. **One role — one token.** `--text` is primary text, `--text2` —
   secondary, `--text3` — tertiary/captions; `--accent` — fills and accents
   (3:1), `--accent-strong` — accent text (4.5:1), `--danger`/`--ok` —
   only by meaning.
4. **Day and night — one family.** A palette keeps its hue family in both
   themes; only lightness/chroma changes. 9 palettes × 2 themes = 18
   combinations, and every one must pass the contrast test.
5. **Accessibility is part of the look.** Visible keyboard focus, semantics
   and ARIA, clear labels, 320px without horizontal scroll,
   `prefers-reduced-motion`, WCAG AA contrast.

## Color and contrast

Mandatory thresholds (checked by `tests/test_design.py`):

- regular text (`--text`, `--text2`, `--text3`) on `--bg`, `--bg2`,
  `--panel`, `--panel2`, `--user-bg`, `--code-bg` — **≥ 4.5:1**;
- `--accent-strong` on `--panel`/`--bg`/`--bg2` and on the active background
  `--accent-soft` — **≥ 4.5:1**;
- `--danger` and `--ok` on surfaces — **≥ 4.5:1**;
- `--accent` as a control/border — **≥ 3:1**;
- primary-button text (`--btn-pri-text`) on both gradient stops
  `--btn-pri-hi`/`--btn-pri-lo` — **≥ 4.5:1**.

Surface roles: `--bg` (page) → `--bg-deep` (depth) → `--bg2`
(area/sidebar) → `--panel` (cards) → `--panel2` (hover/raised layer).
Shadows and overlays are defined at theme level and are not overridden by
palettes.

## Typography

- Base interface font: `--font-name` (`"Trebuchet MS", "Segoe UI",
"Noto Sans", "Noto Sans CJK SC", "Noto Sans SC", "Hiragino Sans",
"Yu Gothic", "Malgun Gothic", system-ui, sans-serif`), 15px,
  line-height 1.5 — the same stack as character names, so headings such as
  "Roleplay" / "Settings" and section captions match the names.
- Tab heading: 17px / 700; settings section headings: 13px / 700,
  uppercase, `--accent-strong`; captions and notes: 12.5–13px, `--text2`.
- Story text (`.md`): Georgia/serif 15.5px — reads like a book;
  user messages use the system font.
- Localization: English is the only canonical source; every language lives
  in a separate dictionary `web/js/locales/<code>.js` (UI) and a server
  pack `server/locales/<code>.json` (prompts). 14 languages are supported:
  en, ru, es, pt-BR, de, fr, it, pl, uk, tr, zh-Hans, ja, ko, id;
  missing keys fall back to English. Placeholders and key sets are checked
  by tests. CJK has fallback fonts and script profiles in
  `language_check`.
- Names (in the roleplay turn header `.who`, story rows `.story-who`, and
  character cards `.card-title`) use a separate moderate font `--font-name`
  (the same stack with CJK fallback), not the book serif: in roleplay chat an
  NPC name sits to the right of its medallion avatar, and in the mirrored
  player card — to its left; it is set in small caps (`uppercase`, tracking
  0.13em) in the accent color (for the player — `--text2`), wraps/breaks
  inside the measure `min(100%, 42ch)` and never leaves the card.
- Code: `ui-monospace, "Cascadia Mono", Consolas, monospace`, `--code-bg`.
- On mobile (`pointer: coarse`), input fields are at least 16px so iOS does
  not zoom the page on focus.

## Space and shape

- Spacing rhythm: 4 / 6 / 8 / 10 / 12 / 14 / 16 / 18 px; cards — 14–18px
  radius, buttons/fields — 8–12px, pills — 999px.
- **Anchoring rule:** `--msg-inset: 12px` sets a single inner padding for
  the game master's bubbles; in the "Scenario" layout (roleplay and story)
  the reply bubble is transparent with no padding, while the 44px medallion
  opens the turn header and defines the book-text indent
  `--rp-indent = 44px + 10px` (for a reply the text starts under the name,
  for the mirrored player card it ends under the name on the right). In the
  sidebar the bottom padding equals the side padding (12px), and
  `.model-chip` uses equal inner padding of 8px. Thin lines (turn separators,
  lines under avatars, director ornament) use a single token
  `--hairline = color-mix(--border 58%, --text3 42%)`. These anchors are
  checked by the UI audit.
- One accent CTA per screen (`.primary`); neighboring actions — `.ghost`.
- Card borders — `1px solid var(--border)`; focus — an accent ring
  `:focus-visible`, not the browser's default white outline.
- In "World", hints (`#lb-match-hint`, `#lb-import-hint`) and the tag row
  are folded into native `<details class="world-fold">` with a compact
  pill label (`Hints` / `Tags (N)`, the arrow flips in `[open]`).
  On touch and narrow screens (`hover: none`, `pointer: coarse`,
  `any-pointer: coarse` or width ≤760px) they are collapsed by default, and
  expanded on desktop; in compact mode selecting a tag automatically folds
  the tag panel, while the active tag and count remain visible in the label.
  The summary touch target is at least 44px.
- Modals/toasts — an opaque panel + `--shadow-float`; the background behind
  the modal does not scroll (`body.modal-open`).
- The send and stop buttons share one slot (`.send-slot`, grid cell): only
  one is visible at a time — Stop replaces Send while generating; this rule
  applies to all chats and composers.
- The tab heading (`.view-head h1`) is shown only when it fits on one line
  with the action frame on the right; otherwise it is hidden completely
  (`title-hidden`) so it does not interfere with buttons — in all tabs and
  modes. Recalculation runs on resize/DOM changes (`syncViewHeadTitles`).
  In chat on narrow screens (≤600px) the tab heading is hidden so it does
  not overlap the text under the collapsed action field.
- The chat top bar is floating (`position: absolute`), content scrolls under
  it; like the bottom composer dock, the bar does not paint a fade strip
  (`background: transparent`), while the overall 16px edge of the stream
  softens the top slightly; the heading gets a light text halo for
  readability. Height is tracked in `--chat-head-space`. The action field
  `.head-actions` (surface `--panel` + `1px solid var(--border)` +
  `border-radius: 12px`, the same recipe as the player card) is collapsed by
  default into a compact toggle `#btn-chat-head` with `aria-expanded`:
  on desktop it expands on hover and collapses 200 ms after the mouse leaves,
  on touch screens — on tapping the toggle (a second tap or a tap outside the
  field collapses it), scrolling chat collapses the field in both modes;
  keyboard focus also expands it.
- Voice input icons are a minimalist wave of 4 strokes (SVG), without a
  microphone emoji; the "down" arrow is a bold line with a tail in the style
  of the sidebar chevron.
- The sidebar handle over content is nearly transparent: 14% `--bg2`, 40%
  `--border` and `backdrop-filter: blur(2px)`, with no shadow, so it does not
  interfere with reading underneath; on hover/focus the background thickens
  to 78% for readability. In the collapsed sidebar it is pinned to the very
  edge (`left: 2px` on desktop, `max(0px, env(safe-area-inset-left))` on
  mobile) and fixed at the same point at the vertical center of the screen
  in both states (expanded/collapsed), with the icon centered via
  `inline-flex`; on touch screens the button is 35px (20% smaller than the
  base 44px) — the buttons and navigation padding themselves do not shift.
- The default palette is `everyday`, which is also first in the list.
- Interface settings include browser reading preferences: font size
  (100 / 110 / 125 / 150%) scales all text via `--font-scale`, and text
  field width (100 / +50% / +100%) widens the chat column, queue and
  composer via `--text-width-scale` (both chats, including the Wizard).
  Values are stored in `localStorage` next to the theme and reset with the
  reset button.
- In chat the composer is aligned to the transcript column (700px) and has
  a soft 14px radius; at rest — a neutral `--border` outline, the accent
  stroke appears only on focus. In the Wizard the width stays 780px. The
  strip reserves `--chat-composer-space` / `--wiz-composer-space` by the
  actual dock height, and an empty input auto-sizes immediately (including
  on mobile) so the placeholder is fully visible before typing starts. On
  touch screens (`isTouchUi`) both composers take short placeholders
  without keyboard-shortcut descriptions (`chat.input_ph_short`,
  `chat.input_ph_rp_short`, `wizard.chat_ph_short`, `wizard.chat_ph_rp_short`),
  saving space; on desktop hints remain. While generating, the input stays
  active: the next message can be typed and queued with `Ctrl+Enter` (in
  both chats — main and Wizard). The queue above the composer supports
  reordering (↑/↓), inline editing (✎), returning to the input (↩) and
  deleting (🗑) right while generating.
- Wallpapers do not break readability: when a background is active
  (`body.wp-on`, only when the picture is actually visible), replies and
  user cards get a soft translucent layer on the panel token (`color-mix`
  86–88% + transparency), while the line under the medallion and indents
  adjust to the card. Without a wallpaper the layer is absent, so the normal
  "Scenario" layout does not change.
- The "down" button is also the auto-scroll control: the offset is computed
  from the live dock height (`--chat-dock-h`), so the button is always above
  the input with a gap and never covers it. Scrolling up pauses following;
  pressing the button returns to the bottom and resumes auto-scroll.
- The spell-check button (`Aa`) opens an accessible menu with a manual check
  and an "auto" mode toggle (large rows on touch screens); auto mode is saved
  in config and checks new replies before saving.

## Avatars

- Character avatars (including the selected player hero) are square images,
  center-cropped and reduced to 256×256 PNG in the browser (canvas) before
  upload.
- In cards — a rounded square (12px); in roleplay messages — a 44px medallion
  with 13px rounding, in the lightbox — 16px; when there is no picture,
  initials (up to two letters) or a placeholder emoji are shown on `--panel2`
  with `--accent-strong` text.
- Roleplay chat is laid out as a book-style "Scenario": NPC replies have no
  bubbles or shadows. A turn is opened by the `.msg-side` header: a 44px
  medallion + a name in small caps (for several speakers — a row of separate
  medallions with names), followed by book serif Georgia 16.5px / 1.72 with
  the `--rp-indent` indent (54px = 44px medallion + 10px gap) and a measure
  of ~64ch. Under the medallion a thin 1px vertical line runs down along the
  avatar axis (`left: avatar/2`, starts 14px below the avatar and runs along
  the prose height, fading out toward the bottom through `--hairline`); it
  appears on NPC blocks and mirrored on the player card, and is hidden at
  ≤600px together with the prose indent. Replies starting with a dash
  (`—`/`–`) get a hanging indent (`.speech`), with the italic muted to
  `--text2`. Turns are separated only by vertical rhythm (26px on desktop,
  16px on mobile), with no horizontal line or diamond; header, prose and
  footer (variants/continue) align to one column.
- Up to 4 images (JPEG/PNG/WebP) can be attached to a player message: the
  picture button `#btn-attach` next to the microphone opens file selection,
  the browser shrinks each photo to 1280px on the long side and re-encodes it
  as compact JPEG (white backing, ~285 KB base64 budget per file), previews
  appear above the composer (`#chat-attachments`, `.pending-image`) with a
  delete button. A photo can be sent without a caption. In history the
  message stores `images: [{mime, data}]` (without the `data:` prefix); the
  server validates MIME, file signature, base64, the limit of 4 items and
  the total budget of 1.6 MB, and on generation failure the text and images
  return to the composer. In the feed photos render as
  `.msg-images > .msg-image-btn` inside the player card/message (in the
  roleplay mirror — with the right `--rp-indent` indent, not on mobile);
  clicking opens the shared lightbox in `.photo` mode (`object-fit:
contain`). For the model, the message becomes an OpenAI-compatible
  multimodal `content` of a text part and an `image_url` with a data URL;
  the text part gets a service scene remark (not saved in history)
  explaining that the hero shows or passes a picture to characters according
  to the scene context, rather than "uploading a file". The public
  actor/director transcript receives a "shows or passes an image" marker;
  the images themselves are attached to actor/director prompts in order of
  appearance. A multimodal model supporting `image_url` is required.
- A player reply is a mirrored copy of an NPC turn on the right side of the
  column (`.msg.user .bubble`): the header is right-aligned (44px medallion
  at the right edge, the name in `--text2` to its left), under the medallion
  on the right runs the same 1px vertical line, the prose is the same Georgia
  16.5px / 1.72 with the `--rp-indent` indent on the right (text ends under
  the name), the measure is `calc(64ch + --rp-indent + 30px)`, the background
  and border match the action field (`.head-actions`: `--panel`,
  `1px solid var(--border)`, 12px radius), fully rounded corners; inner
  padding 12/14px.
- On the phone (≤600px) the book text indent is removed (`padding-left/right:
0`), the vertical line under the avatar is hidden, prose is 15.5px / 1.65,
  the player card takes up to 100% width; the director remark is 13.5px;
  the avatar medallion stays 44px.
- Avatar size is unified — 44px at all widths (also a convenient touch
  target); a click opens the enlarged lightbox.
- Multiple characters in one reply appear as separate 44px medallions with
  captions in the turn header, not as a shrunken stack.
- In the scene cast window, next to the location, a free-form time label is
  set ("evening", "an hour later", "day 2, morning"). This is not a clock
  and not a calendar: the string is shown to the game master, narrator,
  actors, director and chronicler as canonical current-scene context, and it
  is updated by the user; the model does not parse or recompute time on its
  own.
- In the chat header there is a compact cast widget of two separate clickable
  zones without visible names: on the left the player hero avatar (in
  roleplay; hidden in story mode), on the right a stack of NPC avatars. NPC
  avatars overlap like dominoes; at most three are visible, the rest fold
  into a `+N` badge. Character names and the scene location are available
  only in `title`/`aria-label`; clicking the left zone opens hero selection,
  clicking the right opens scene cast/NPC selection.
- The director description is a separate `kind: "director"` segment in the
  reply: a centered borderless remark on the page background (no bubble,
  shadow, avatar or rail), at most `52ch`; the "Director" caption is set in
  the name font, 9.5px small caps, in `--accent-strong`, with 26×1px lines
  on both sides. The remark text is Georgia italic 14.5px / 1.62 in
  `--text2`; the contrast of caption and text on `--bg` is checked in all
  palettes. The button panel stays on the last segment of the reply.
- Story mode keeps the borderless book text of a reply (serif 16.5px/1.72),
  but without roleplay medallions, "You"/"Model" labels and the vertical
  line. The user's direction folds into a muted one-line turn header with a
  ▸/▾ arrow (click expands the full text), separated from the reply by a
  thin horizontal line with the same token and fade as the roleplay vertical
  line. Scene place and time are set in the scene window in both modes and
  reach the narrator prompt. The Wizard keeps its previous bubble column and
  button panel without avatars.
- Message action buttons are scaled 20% smaller than base (toolbar `10.5px`,
  touch targets 35px); on desktop the panel appears on hover/focus and sits
  inside the bubble in the bottom-right corner, on touch screens — on
  tapping the message. The same rule applies to all chats (story, roleplay,
  Wizard) and to cards in "World & characters": cards have compact icon
  buttons Edit/Export/Delete in the same panel over the card in the
  bottom-right corner.

## Motion

- Transitions 0.12–0.3s, only on `transform`/`opacity`/color/shadow.
- `@media (prefers-reduced-motion: reduce)` disables smooth scrolling and
  long animations; appearance/state changes must not depend on animation
  alone.

## Pre-commit checks

```bash
npm run lint                 # ESLint + Stylelint + html-validate
python3 tests/run_tests.py test_design test_tooling
npm run audit:ui             # Playwright + axe: all tabs, 2 themes, 320px
scripts/ci.sh                # full local CI
```

`npm run audit:ui` uses the system Chrome/Chromium (or `CHROME_PATH`), starts
an isolated server on a temporary data directory and does not touch working
stories. Screenshots for manual review can be saved with the command
`UI_AUDIT_SCREENSHOTS=/tmp/lorewick-shots npm run audit:ui`.
