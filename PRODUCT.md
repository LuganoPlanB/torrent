# planb-torrent

<!-- impeccable:product-schema 1 -->

## Platform

Linux x86_64 desktop and terminal. The Impeccable mobile/web platform enum does not describe this native SDL/OpenGL application.

## Stack

The assigned brief requires C++20, Dear ImGui, ImKit and Clay for the desktop. Desktop dependencies remain separate from the musl terminal recipe.

## Users

From the implementation brief: keyboard and mouse users managing the same transfers as the scriptable CLI. Assumption for this surface: a workstation user routinely scans many transfers and opens details without losing their place.

## Product Purpose

Provide a verified static rTorrent distribution, then a scriptable and graphical client around one authoritative session.

## Operating Context

The CLI starts and owns the engine. Desktop clients consume its snapshots and commands; they must never create a second owner. Tests use private local data and loopback peers.

## Capabilities and Constraints

The desktop offers navigation plus asynchronous add, pause, resume and snapshots
from an already running L5 session. Pending operations and errors are explicit.
Without a session argument it uses labeled demonstration data. Existing terminal
invocation, static build and installer are preserved.

## Brand Commitments

The brief specifies an rTorrent-inspired, dense, readable workflow with a transfer list, details and status bar. Selection persists by info hash, independently of row order.

## Evidence on Hand

docs/session.md and docs/cli.md specify shared state and stable IDs. The pinned upstream rtorrent source supplies navigation behavior. There are no commercial claims or supplied graphical assets.

## Accessibility & Inclusion

The brief requires visible keyboard focus and legible layouts at 100% and 150% font scale, at 1024x768 and 1600x900. Native screen-reader support is not established by Dear ImGui rendering.

## Open Decisions

The workstation scene is inferred from the explicit brief, without a new user interview: this executor reports only to the supervisor. No standing aesthetic or workflow preferences are inferred for unrelated future surfaces.
