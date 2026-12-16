---
name: BKK StreetSmart
description: The answer is an expressway sign, what to watch is a yellow warning sign, the rest is a plain list.
colors:
  sign: "#0b4da2"
  sign-warn: "#ffc400"
  sign-ink: "#14212e"
  sign-stop: "#b3141f"
  sign-nodata: "#4b5a68"
  ground-light: "#e9edf0"
  surface-light: "#ffffff"
  raised-light: "#dde3e8"
  seam-light: "#c6ced5"
  seam-strong-light: "#8c9aa6"
  ink-light: "#14212e"
  muted-light: "#4d5c69"
  action-light: "#0b4da2"
  action-hover-light: "#083b7d"
  ok-light: "#17683a"
  watch-text-light: "#854d0e"
  act-text-light: "#b3141f"
  ground-dark: "#0f1820"
  surface-dark: "#17232e"
  raised-dark: "#21303d"
  seam-dark: "#2d3d4b"
  seam-strong-dark: "#4a5d6f"
  ink-dark: "#f2f5f7"
  muted-dark: "#aab7c2"
  action-dark: "#8dbbf2"
  action-fill-dark: "#1d62bd"
  ok-dark: "#56d364"
  watch-dark: "#facc15"
  act-text-dark: "#ff7b72"
  yours-light: "#8250df"
  yours-dark: "#c678dd"
typography:
  family: "Bai Jamjuree, ui-sans-serif, system-ui, sans-serif"
  verdict: { fontSize: "clamp(40px, 9vw, 108px)", fontWeight: 700, lineHeight: 1.2 }
  headline: { fontSize: "20px (30px from 640px)", fontWeight: 600 }
  section: { fontSize: "24px", fontWeight: 700 }
  page-title: { fontSize: "26px", fontWeight: 700 }
  body: { fontSize: "15-17px", fontWeight: 400 }
  figure: { fontFeature: "tabular-nums" }
rounded: { sign: "20px (24px from 800px)", panel: "12px", control: "8px", plate: "6px", pill: "999px" }
---

# Design System: BKK StreetSmart

## Overview

**North star: the road sign.** A driver reads a sign in a second. The home page answers "ตอนนี้ออกไปได้ไหม" the same way: one big blue expressway sign, then the things to watch as Thai yellow diamond signs, then everything that is fine as a plain list. Chosen by the owner on 2026-12-17 from three prototypes (branch `prototype/home-directions`, variant A). It replaces the earthy green console and its photo hero.

- The sign is the only large area of colour. The page around it is concrete grey, with lists split by 1px seams and no boxes.
- One typeface, Bai Jamjuree, for everything. Size and weight make the order, not a second family.
- Light and dark are twins. The signs keep the same colours in both, as on the road.

## Colors

- **Sign blue** (`--c-sign`, `--c-primary-fill`): the answer, filled buttons, the selected item. In dark mode text links and the current page use the lighter `action-dark`.
- **The sign changes with the answer:** blue = go (also "go, but watch"), red = wait if you can, grey = the data is not in. Never blue without data.
- **Warning yellow** (`--c-sign-warn`): only the diamond signs. A serious one is red with white.
- **State colours** (`.tone-green|yellow|red|neutral`, read as `--t-*`): text of an answer. Always with a Thai word.
- **Yours violet**: only what belongs to the viewer (เขตของฉัน).
- **Orange, blue tints and so on** on other pages mean flood, water or level bands, not decoration.

## Typography

Bai Jamjuree 400, 500, 600 and 700, loaded from Google Fonts. h1 and h2 are always 700. Figures use `.num` (digits of one width). Tailwind's steps are one notch up (xs 13px, sm 15px, base 17px) because Thai glyphs run small. Nothing on new work goes below 13px.

## Layout

- **Wide screens (from 1024px):** a 64px top bar with the menu button, the name, five main pages, alerts, theme and my district. Page search joins from 1536px. All pages are in the menu drawer.
- **Phones:** a 56px top bar with the page title, and the five-item bottom bar. The drawer is the same one.
- **Home:** 1120px wide: sign, tools row (time of the data, refresh, emergency), warning signs beside the calm list, roads to avoid beside ออกกี่โมงดี and the ask-AI box, then the folded details. Other pages go up to 1400px.
- Touch targets are 44px or more.

## Components

- **Road sign** (`.road-sign`): white on colour inside a white line 9px from the edge. Holds the question, the answer (the page's only h1), one sentence, and one more line of detail if there is one.
- **Warning sign** (`.warn-sign`): a 128px diamond with one line icon. Under it the answer, the question, how old the data is. The whole thing is one button.
- **Calm list**: icon, question, answer in its state colour, age of the data. Rows of 56px on seams.
- **Distance plate** (`.km-plate`): the km of jam beside a road name.
- **Buttons**: pills, 44px. Inputs and segmented controls have 8px corners.
- **Emergency**: a solid red pill in the tools row on home, a round red button on other pages.
- **Cards** (other pages and the details): white or `surface-dark`, 1px seam, 12px corners, no shadow.
- **Charts**: bars in toned-down state colours; only the current hour is bright. Rankings use neutral bars that show the value they are sorted by.

## Motion

Panels open along one axis in 0.28s. Colour changes take 150ms. No glow, no zoom on hover, no springs on figures. Reduced motion turns all of it off.

## Do and don't

- **Do** put the answer first and make it the largest thing on the screen.
- **Do** say how old the data is, and say it in the watch colour when it is too old.
- **Do** use the `--c-*` tokens and `tone-*` classes before any Tailwind palette colour.
- **Don't** use a diamond for something that is fine, or yellow for decoration.
- **Don't** draw a check with missing data as fine.
- **Don't** put boxes around lists on the home page, or cards inside cards.
- **Don't** add a second typeface.

## Known drift (recorded, not canonized)

Other pages and four of the five detail tabs on home (all but รถติดตอนนี้) still have nested cards, saturated chart bars and 10-11px text. They take only the colours and the typeface from this system. The earthquake page is its own app with its own look.
