# 02 UI spec: look, tokens and components

The reference designs are the 10 clickable screens in `design/screens/*.dc.html` (also on the ZYROX app screens design canvas). Build the Next.js screens to match them. Tokens live in `design/tokens.css` and `design/tokens.json`; map them into `tailwind.config.ts`.

## 1. Brand

- **Logo**: hexagon outline in Ink with two horizontal bars and an Orange diagonal (the Z), small white dot with orange ring in the centre. SVG source in `design/logo.svg`. Minimum size 24 px. Wordmark "ZYROX" in Space Grotesk Bold, letter-spacing 0.03em.
- **Feel**: light, bright, calm. White cards on a soft grey-blue page. Orange is the action and attention colour; green means safe/done; amber means waiting; red means blocked/danger.

## 2. Colour tokens

| Token | Hex | Use |
| --- | --- | --- |
| `--ink` | #1B2433 | Main text, primary buttons, logo |
| `--ink-2` | #3B4556 | Secondary text |
| `--muted` | #5B6676 | Labels, hints (passes 4.5:1 on white) |
| `--page` | #F4F6FA | Page background |
| `--surface` | #FFFFFF | Cards, side menu, header |
| `--surface-2` | #F7F9FC | Inset boxes (email body, facts) |
| `--line` | #E3E8F0 | Card borders |
| `--line-strong` | #C9D3E3 | Input borders, secondary button borders |
| `--orange` | #FF6A13 | Brand fill: chart bars, selected-row marker, logo Z |
| `--orange-text` | #C2410C | Orange text and orange buttons with white text |
| `--orange-deep` | #9A3412 | Text on pale orange |
| `--orange-pale` | #FFE9DB | Active menu item, highlights |
| `--orange-wash` | #FFF7F1 | Selected list row |
| `--blue` | #5B8DEF | Avatar, cost bar, info dots |
| `--blue-text` | #23479E | Topic chips text, source links |
| `--blue-pale` | #E4ECFD | Topic chips |
| `--green` | #2FA66F | "Answered by AI" bar, success dots |
| `--green-text` | #14653B | Success text |
| `--green-pale` | #DFF6EA | Success chips, encryption badge |
| `--amber-text` | #7A4F00 | Waiting text |
| `--amber-pale` | #FFF4D6 | Waiting/reason chips |
| `--red` | #D9483B | Blocked dots |
| `--red-text` | #A3271D | Danger text |
| `--red-pale` | #FDE7E5 | Danger chips |

Never put white text on `--orange` (#FF6A13); use `--orange-text` for filled orange buttons.

Status colour always comes with a word (chip text), never colour alone.

## 3. Type

| Style | Font | Size / weight |
| --- | --- | --- |
| Page title (h1) | Space Grotesk | 30 px / 700, letter-spacing -0.02em |
| Card title (h2) | Space Grotesk | 18 px / 700 |
| Big number | Space Grotesk | 38 px / 700 |
| Body | Inter | 14–15 px / 400–500, line-height 1.5 |
| Label (caps) | Inter | 12 px / 600, uppercase, letter-spacing 0.1em, `--muted` |
| Numbers, IDs, times | JetBrains Mono | 12–13 px / 400–500 |

## 4. Spacing, radius, shadow

- Spacing scale 4/8/12/16/20/24/32 px. Page padding 28px 32px; card padding 20–22 px; grid gaps 16 px.
- Radius: cards 18 px, inner boxes 12 px, buttons 10–12 px, chips 999 px.
- Borders over shadows: cards use `1px solid --line`, no shadow.
- Content max-width 1280 px.

## 5. Layout shell

- Left side menu 232 px (white, right border): logo, group "Work" (Overview, Inbox, Needs approval with orange count badge, Spam with grey count, Chats, Audit and traces), group "Setup" (Knowledge, Connectors, Settings), green encryption card at the bottom.
- Active menu item: `--orange-pale` background, `--orange-deep` text, weight 600, `aria-current="page"`.
- Top header (white, bottom border): search pill (44 px tall), "Encrypted from inbox to reply" green badge, notifications button, avatar + name + "Tenant · Role".
- Under 768 px: menu becomes a top drawer opened by a menu button; header wraps; tables scroll inside their card.

## 6. Components (build once in `apps/dashboard/src/components/`)

| Component | Notes |
| --- | --- |
| `Button` | variants: primary (ink bg, white), accent (orange-text bg, white), secondary (white, line-strong border), danger-outline (white, red text); min height 44 px (38 px in table rows) |
| `Chip` | tones: topic (blue), success, waiting, danger, neutral; 12 px / 600 |
| `StatTile` | caps label, big number, one-line note; optional link variant (orange wash) |
| `FilterChips` | pill buttons with optional count; selected = ink bg, white text, `aria-pressed` |
| `Segmented` | 3-option control used for range and per-topic mode |
| `ListRow` | selectable row button with 4 px left marker (orange when selected) |
| `DetailPanel` | card with title, meta line, sections |
| `FactsBox` | inset box with list of facts or sources |
| `CheckChips` | green chips with tick for passed guardrails |
| `Timeline` | trace steps: coloured dot, title, detail, mono timing, connecting line |
| `DataTable` | header in caps label style, row borders `#EEF2F8`, horizontal scroll wrapper |
| `ConnectorCard` | letter tile, name, status chip, description, detail (mono), Connect/Manage |
| `Toggle` | switch with `role="switch"`, orange-text when on |
| `ChatBubble` | customer (white, left) / AI (ink, right) / agent (orange-text, right), source line under AI |
| `BarChart` | single-series vertical bars, 4 px rounded tops, hover tooltip, y-axis 4 ticks, recessive grid |
| `EmptyState`, `ErrorState`, `Skeleton` | every list and card has all three |

## 7. Interaction rules

- Selection in list/detail screens updates the URL (`/inbox?msg=…`) so links and back button work.
- Optimistic updates for approve/reject/release with rollback on error and a toast.
- Live updates (queue count, chats) via the agent WebSocket; no polling faster than 30 s.
- Confirm dialogs for: kill switch off, block sender, disconnect connector, auto-send on, retire document.
- Keyboard: `/` focuses search; approval queue A/E/R/J/K.

## 8. Accessibility checklist

Real `<button>`/`<a>`/`<label>`; icons decorative with `aria-hidden`, icon-only buttons have `aria-label`; visible focus ring (2 px `--blue`); contrast 4.5:1 for text; targets 44 px; every chart has a table alternative; respects `prefers-reduced-motion`.

## 9. Icons

Simple 24 px stroke icons, 1.8 px stroke, round caps. Use `lucide-react` equivalents: LayoutGrid (Overview), Inbox, CircleCheck (Needs approval), ShieldX (Spam), MessageSquare (Chats), Activity (Audit), BookOpen (Knowledge), Plug (Connectors), SlidersHorizontal (Settings), Lock, Search, Bell. No emoji.

## 10. Screen map and routes

| # | Screen | Route | Design file |
| --- | --- | --- | --- |
| S1 | Sign in | `/login` | `Login.dc.html` |
| S2 | Overview | `/` | `Main.dc.html` |
| S3 | Inbox | `/inbox` | `Inbox.dc.html` |
| S4 | Needs approval | `/approvals` | `Review.dc.html` |
| S5 | Spam | `/spam` | `Spam.dc.html` |
| S6 | Chats | `/chats` | `Chats.dc.html` |
| S7 | Audit and traces | `/audit` | `Audit.dc.html` |
| S8 | Knowledge | `/knowledge` | `Knowledge.dc.html` |
| S9 | Connectors | `/connectors` | `Connectors.dc.html` |
| S10 | Settings | `/settings` | `Settings.dc.html` |

The `.dc.html` files are readable HTML with inline styles: open one to copy exact spacing, sizes and sample copy. The sample data inside them (Acme Retail, Neha Sharma, amounts) is fake and is good seed data for MSW mocks and Storybook.

## 11. As built (M2)

- Tailwind 4 is configured in CSS (`apps/dashboard/src/app/globals.css`), which imports
  `design/tokens.css`. There is no `tailwind.config.ts`.
- Added tokens for colours the designs used without a name: `--orange-tint`, `--green-wash`,
  `--green-border`, `--surface-3`, `--field`, `--red-border`, `--yellow`, `--neutral-dot`.
- For 4.5:1 contrast, the header avatar is blue text on pale blue (the design has white on blue).
- Radix Dialog is used directly and styled with the tokens; no generated shadcn/ui files.
- Money limits show ₹4,999 (product decision); the design files still show ₹10,000.
