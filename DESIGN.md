---
name: planb-torrent desktop
description: Dense transfer navigation around one shared session
colors:
  ink: "#1f3045"
  muted: "#4d5e70"
  focus: "#1f57a6"
  completed-text: "#14664d"
  warning-text: "#a63b1a"
typography:
  body:
    fontFamily: "Inter"
    fontWeight: 400
spacing:
  pane-gap: "0.5em"
components:
  active-pane:
    textColor: "{colors.ink}"
---

## Overview

An Operate surface for repeated scanning, selection and inspection. The
daylight workstation scene is an implementation assumption from the brief.
The host starts from ImKit PrecisionLight with Compact density and one blue
accent, using its pinned semantic control tokens rather than a second theme.

## Colors

Ink and muted text distinguish primary values from explanations. Focus blue
identifies the active navigation pane and selected row. Completed and warning
text always accompanies an explicit state label. Native controls use ImKit's
semantic hover, disabled and focus tokens.

## Typography

Inter Regular is loaded by the host from the executable's desktop-assets
directory. ImKit owns the body-size projection; the host applies scale once
before NewFrame. The tested scales are 1.0 and 1.5. Byte values use consistent
binary units and one decimal when scaled.

## Layout

Clay places list, details and status in logical ImGui coordinates. Below 75
current font heights of usable width, details move below the table; otherwise
they occupy a 23-font-height side pane. At compact table widths, completed
and total byte columns disappear and remain in details. List and detail panes
retain independent scrolling. Pane gaps scale with the font. Selection lives
in application state by full info hash, independently of visible row order.

## Elevation & Depth

Panels use a single border and tonal surface separation. A full two-pixel blue
outline and text identify the active navigation pane. There are no decorative
shadows or entrance animations.

## Shapes

ImKit's preset corners and compact standard controls remain consistent.
State badges are small labels; panes are workspace regions rather than cards.

## Components

The view picker, transfer selectables, tabs and read-only identity field use
ImKit's native-compatible controls. Typed ProgressTrack compositions show
completion. Clay places ImGui child windows; native tables supply fixed
headers, resizing, row clipping and mouse/keyboard behavior.

## Do's and Don'ts

Keep full names available in details and tooltips when table labels ellipsize.
Use a stable metadata-independent selectable label; display hash characters
literally and escape row line breaks. Reveal offscreen selections without
centering rows that are already visible. In details, Left/Right choose the
Overview/Identity tab; Escape returns to the transfer list.
Keep focused panes, native widget focus, selected IDs and connection status
distinct. Label illustrative data. Do not invent transfer rates, peers,
session connections or engine actions unsupported by the shared contract.
