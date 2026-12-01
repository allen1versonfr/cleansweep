# CleanSweep design direction

Set by the product owner on 2026-11-30: **its own look, built from the app icon's deep teal, following the Windows
light/dark setting with both themes working**, and a web UI in a native window (pywebview). Values marked
*chosen by the agent* were picked to carry that out and can be changed here.

## Identity

- **Personality: a careful tool you trust with family photos** (*chosen by the agent*). Modern and confident,
  but the job is deciding what to remove, so the screen stays calm: the photos are the loudest thing on it.
- **Theme: follows Windows.** Light and dark are both first-class; every colour below exists in both.
- **Motion: hover and focus feedback, and progress.** Nothing moves on its own. Respects "reduce motion".

## Colour

One accent, the icon's teal. Used only for the main action on a screen, the selected keeper, and progress.

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--bg` | `#f3f6f5` | `#0e1413` | window |
| `--panel` | `#ffffff` | `#162120` | cards, sidebar |
| `--raised` | `#e8eeec` | `#1f2c2a` | inputs, hover, preview backdrop |
| `--line` | `#d5dfdc` | `#2a3936` | borders |
| `--tx0` | `#13201d` | `#e7efed` | main text |
| `--tx1` | `#3d4d49` | `#b7c6c2` | secondary text |
| `--tx2` | `#5a6a66` | `#93a5a0` | dimmest text (labels) |
| `--accent` | `#166e60` | `#45c4a9` | main action, selected keeper, progress |
| `--accent-2` | `#0f5a4e` | `#5fd3ba` | accent hover / pressed |
| `--on-accent` | `#ffffff` | `#04201a` | text on accent |
| `--warn` | `#8a5300` | `#e8a94a` | look-alike sets: "check before merging" |
| `--danger` | `#b3261e` | `#f2777a` | dry run off: merges really move files |

Light is the icon's teal as is; dark lifts it (*chosen by the agent*) so it reads on near-black. Neutrals carry a
slight teal tint so the window belongs to the icon.

The viewer is always dark, in either theme, using the dark column: photos are judged against a neutral dark
surround, as in any photo app (*chosen by the agent*).

**Measured contrast (WCAG):** text 4.8:1 at worst (`--tx2` on `--raised`, light), accent 5.2:1 at worst, text on
accent 6.1:1 (light) and 7.9:1 (dark). Warning and danger 5.3:1 at worst.

## Type

- **Segoe UI Variable** (falls back to Segoe UI), the Windows system font (*chosen by the agent*): the app
  follows the Windows theme, so it uses the Windows typeface too, and it needs no bundled font.
- Scale: body 14px; screen titles 22px / 650; set titles 17px / 600; labels 12px / 600.
- File paths: the subfolder name in the text colour and semibold, the rest of the path dimmer. This is the
  app's typographic voice: which folder a copy lives in is what every decision turns on.

## Shape

- Radius: 10px on cards and the preview, 8px on buttons and inputs, 6px on tags. No pill buttons.
- Shadow only on the selected keeper card, to lift it above the copies that will move.

## Identity motif

The icon's two overlapping photos: the copy you keep sits in front, the copies that move sit behind, dimmed.
In review, cards that will move are shown at reduced emphasis with "Moves to _duplicates"; the keeper card is
raised with the accent ring.

## Dials

`Dial: ENERGY 2 / RHYTHM 2 / MOTION 1` (*chosen by the agent*)

- ENERGY 2: confident type and one clear accent, photos large; not a showcase page.
- RHYTHM 2: every screen is a header + content + action bar, with the review screen breaking it for the set list.
- MOTION 1: hover/focus states (120 ms) and progress only.

## Not changed without asking

- The app icon (`assets/icon.ico`, `ui/icon.png`).
