# Web source in Python projects

The `web-literal-source` rule reports Python expressions that contain HTML,
CSS, JavaScript, or TypeScript. It applies to tests and tooling as well as
application code.

## Before

```python
def render(title: str) -> str:
    return (
        '<main class="panel">'
        f"<h1>{escape(title)}</h1>"
        '<button onclick="this.hidden = true">Dismiss</button>'
        '<style>.panel { display: grid; }</style></main>'
    )
```

## After

Put the structure and the title slot in `panel.html`.

```html
<main class="panel">
  <h1>$title</h1>
  <button type="button" data-dismiss>Dismiss</button>
</main>
<link rel="stylesheet" href="panel.css">
<script type="module" src="panel.js"></script>
```

Keep the style in `panel.css` and author the event listener in `panel.ts`.
Compile `panel.ts` to `panel.js` before packaging.

```css
.panel {
  display: grid;
}
```

```typescript
const dismiss = document.querySelector<HTMLButtonElement>("[data-dismiss]");
dismiss?.addEventListener("click", () => {
  dismiss.hidden = true;
});
```

The Python shell reads the packaged template and supplies the escaped title.

```python
from html import escape
from importlib.resources import files
from string import Template


def render(title: str) -> str:
    page = files("example").joinpath("panel.html").read_text(encoding="utf-8")
    return Template(page).substitute(title=escape(title))
```

Use named assets for parser samples and hostile markup in tests. If the command
delivers a single HTML file, compose the packaged assets into the template and
encode dynamic data for its destination. JSON embedded in a script element
and plain text in an HTML element require different escaping.
