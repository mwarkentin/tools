# Tools

Small single-file HTML tools, mostly built with help from LLMs. Each one is a
plain `.html` file you can read with View Source.

The [colophon](https://tools.michaelwarkentin.com/colophon) lists every
tool's commit history, with links to the chats and agent sessions that wrote
them. The code lives in
[mwarkentin/tools](https://github.com/mwarkentin/tools).

<!-- recently starts -->
<!-- recently stops -->

## Infrastructure

- [Cron explainer](https://tools.michaelwarkentin.com/cron-explainer): describe a cron expression in plain English and list its next runs in Toronto time, or any other time zone
- [Kubernetes quantities](https://tools.michaelwarkentin.com/k8s-quantity): convert and add up CPU and memory quantities like `500m` and `2Gi`

## Text and logs

- [Log prettifier](https://tools.michaelwarkentin.com/log-prettifier): turn pasted JSON or logfmt logs into readable lines, filter them by level, and copy the result as Markdown

## Travel

- [Road trip weather](https://tools.michaelwarkentin.com/road-trip-weather): see the forecast along a driving route for the time you'll reach each place, compare departure times, save trips for later, and see what's left of one on the way

## How things work

- [How passkeys work](https://tools.michaelwarkentin.com/passkeys): make a pretend passkey, try to break in, and see how Road trip weather and Letterfield use one to lock up what you save and bring it to your other devices

## macOS

- [clipfix](https://github.com/mwarkentin/tools/blob/main/macos/clipfix.swift): background helper that adds a PNG to the clipboard when an app copies an image as TIFF only (Monosnap does), so pastes arrive as `.png` instead of a large `.tiff`. Install with `curl -fsSL https://tools.michaelwarkentin.com/macos/install-clipfix.sh | bash`
