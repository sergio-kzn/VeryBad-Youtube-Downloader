"""Сборка инлайн-спрайта Lucide для webapp/index.html.

Читает resources/icons/*.svg, склеивает их в <symbol id="icon-имя"> и
инжектит между маркерами <!-- icons:begin --> / <!-- icons:end --> в
index.html. Инлайн (а не fetch) — без вспышки незакрашенных кнопок и
без лишних запросов; stroke="currentColor" в исходниках Lucide даёт
перекраску под тему через CSS color бесплатно.
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent
ICONS_DIR = ROOT / "resources" / "icons"
INDEX = Path(__file__).resolve().parent / "index.html"

BEGIN = "<!-- icons:begin (собирается webapp/build_icons.py) -->"
END = "<!-- icons:end -->"


def build() -> int:
    symbols = []
    for path in sorted(ICONS_DIR.glob("*.svg")):
        raw = path.read_text(encoding="utf-8")
        m = re.search(r"<svg[^>]*>", raw)
        if not m:
            continue
        open_tag = m.group(0)
        vm = re.search(r'viewBox="([^"]+)"', open_tag)
        if not vm:
            continue
        body = raw[m.end():raw.rfind("</svg>")]
        # Перекраска под тему: жёсткий stroke -> currentColor
        body = re.sub(r'stroke="#[0-9a-fA-F]{3,8}"',
                      'stroke="currentColor"', body)
        name = path.stem
        symbols.append(
            f'<symbol id="icon-{name}" viewBox="{vm.group(1)}">{body}</symbol>')
    sprite = ('<svg xmlns="http://www.w3.org/2000/svg" '
              'style="display:none" aria-hidden="true">'
              + "".join(symbols) + "</svg>")
    html = INDEX.read_text(encoding="utf-8")
    if BEGIN in html and END in html:
        pre = html[:html.index(BEGIN)]
        post = html[html.index(END) + len(END):]
        html = pre + BEGIN + "\n" + sprite + "\n" + END + post
    else:
        html = html.replace("<body>", "<body>\n" + BEGIN + "\n" + sprite
                            + "\n" + END, 1)
    INDEX.write_text(html, encoding="utf-8", newline="\n")
    return len(symbols)


if __name__ == "__main__":
    print(f"icons injected: {build()}")
