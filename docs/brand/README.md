# The Kochet brand

How Kochet looks and speaks. Accepted by the owner on 2026-12-25 (#1519). These are the colours of the brand; the default
theme of the app is chosen separately (#1504).

| Night | Day |
|---|---|
| ![The scene at night](scene-night.png) | ![The scene by day](scene-day.png) |

`scene.html` is the reference: open it for the night, with `#day` for the day. Its data is invented and its buttons do
nothing.

## The scene

The rooster keeps watch on the edge of the window where the work goes on. The agents are busy; he calls when the decision
is the owner's.

- He stands with his feet on the top edge of Kochet's window. He never floats and never covers the work.
- The light of the horizon is right behind him and is the brightest part of the scene, so he is seen at night too.
- Night and day are one place. Light, colour and sky change; the land stays.
- Only the rooster and the world around him are made of pixels, and his are the coarser ones. The window and the text are
  crisp.
- The window shows a real moment of work: a decision and what it rests on.
- Agents are named by their role: writer, reviewer. Kochet belongs to no agent, so no brand of one is in a picture or in a
  headline.
- Text stays off the glow. Its contrast is measured at the worst pixel under the letters: at least 4.5:1, for the large
  heading at least 3:1.
- No huts, no fences, no fairy tale.

Free to change: the outline of the mountains, the clouds, the trees at the sides, the lights in the valley, and where along
the edge the rooster stands.

## The rooster

`kochet.svg`, 25 by 22 cells, both eyes on one side of the head. The drawing is final.

- One cell is a whole number of pixels: 8 on a computer, 6 on a phone, never less than 2 (50 px wide). Below that the eyes
  run together, and the icon takes his place.
- Do not stretch, tilt, recolour or outline him.
- Do not put him on a large red area, or on a dark one without light behind him.

## The icon

His head close up on a tile of the day sky, `#69B2F2`. Accepted by the owner on 2026-12-25 (#1520).

| File | Grid | Use |
|---|---|---|
| `icon-small.svg` | 16 by 16 | a browser tab, 16 and 32 px |
| `icon.svg` | 24 by 24 | an app icon and anything square from 48 px |
| `avatar.svg`, `avatar.png` | 32 by 32 | a round frame: the head is smaller, so the circle cuts no eye and no beak |

The tile is always there: without it the black head is lost on a dark tab. The files have square corners; the place that shows
them rounds them.

## The logo

`kochet` in lower case, Onest Bold, then a square red dot. The side of the dot is 0.18 of the font size, the gap before it
0.1, the letter spacing -0.03. The dot belongs to the logo only; in text the name has none.

## Colours

| Meaning | Night | Day | Use |
|---|---|---|---|
| Window | `#0F1728` | `#FBFCFE` | the ground the work is on |
| Text | `#EEF3FF` | `#131C2E` | contrast with the window 16:1 |
| Second text | `#B3C0DC` | `#465474` | time, agent, details; 9.8:1 and 7.4:1 |
| You are needed | `#F0A93B` | `#F0A93B` | only this meaning; a fill with `#17130F` on it (9.2:1), never text by day (2.0:1) |
| At work | `#86B6FF` | `#2563C4` | an agent or a check is busy; 8.6:1 and 5.6:1 |
| Done | `#74CBA0` | `#1C7A4C` | passed, merged; 9.2:1 and 5.2:1 |
| The rooster's red | `#D8392B` | `#D8392B` | his comb and wattle, the dot of the logo; no other red on the landing page and in the README |

The main button of a page, "Установить", is neutral: light at night, dark by day.

## Type

Onest for headings, text and buttons; JetBrains Mono for code, task numbers and times. No pixel fonts. On a phone text is at
least 15 px and code at least 13 px.

## The voice

Short and to the point; in Russian it says "ты". It says what happened and what is needed from the reader. The drawing jokes,
the text does not. It promises only what Kochet already does.

| Yes | No |
|---|---|
| Нужен ты: сливаем? | Требуется подтверждение пользователя |
| Ревью вернуло: кавычки ломают столбцы | Упс! Что-то пошло не так |
| Слито за 18 мин | Ку-ка-ре-ку! Задача готова! |
| Агенты работают по твоим правилам | Революция в разработке с силой ИИ |

## Not decided yet

- Motion: its rules come after the owner accepts a moving example. The rooster is not put together from cubes.
- Similar marks are looked for in the trademark registers before the first public use.
