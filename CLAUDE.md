# Shareboard

## UI rule: no text, icons only

The app must not show any text in its interface: no headings, button labels,
placeholders, status messages, dialog copy or tooltips (`title` attributes).

- Use inline SVG icons (the `<symbol>` set at the top of `index.html`).
- Give icon-only controls an `aria-label`. It isn't visible, and screen readers need it.
- The only exceptions are the browser tab `<title>` and the user's own shared text.
- Image buttons sit on top of the thumbnail and stay visible (touch screens have no hover).
