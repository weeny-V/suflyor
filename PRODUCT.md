# Product

<!-- impeccable:product-schema 1 -->

Short product record for design work. The full specification, which always wins, is
`docs/specs/2026-12-18-suflyor-design.md`.

## Platform

web

## Users

The author and their friends: people in a live online call (an interview, an exam, a class, a team
call) who have to answer a question within seconds. They speak Russian, Ukrainian and English and
may switch between them in one phrase.

How the answer is used: **the user reads the full text aloud, almost word for word**
[user, 2026-12-19]. The short points above it are a header to get the idea, not the main thing.

## Product Purpose

Suflyor listens to the other side of the call, notices a question and writes an answer that can be
spoken, first of all from the user's own files. Success: the words are on the screen about 2 seconds
after the question and can be read aloud without stumbling.

## Positioning

A window that only its user can see: it is left out of screen shares, window lists and Alt+Tab.

## Operating Context

- **Overlay**: over the call window all the time, so over anything, light or dark. Three fixed sizes:
  360x420, 420x600, 520x780. Read in glances away from a person's face.
- **Main window** (900x640, can be resized): before the call, to choose a profile with files, enter
  keys, set languages. Not looked at during the call.

## Capabilities and Constraints

- Nothing may open a system window, since a screen share would show it: no context menus, `title`
  tooltips or native `<select>`.
- Over the overlay there is only the arrow cursor; the overlay never takes the focus and is not
  resized by its edges.
- A new question brings the list of answers back to the top; text being read does not jump while the
  rest of an answer arrives.
- Fonts and pictures ship inside the app; nothing is loaded from the network.
- API keys are never shown.
- All interface texts are in Russian, in `app/ui/strings.ts`.

## Brand Commitments

The name «Суфлёр» (prompter). No other fixed assets or looks.

## Product Principles

1. The answer comes first; everything else in the overlay is quieter than it.
2. The user always understands why there is no answer, in plain words and with what to do.
3. Nothing moves or flashes without a reason: the user is looking at a person, not at us.
4. The same control looks and works the same in both windows.

## Accessibility & Inclusion

Text must be readable over any window behind the translucent overlay, light or dark (WCAG AA
contrast in the worst case). Everything in the main window works with the keyboard.
