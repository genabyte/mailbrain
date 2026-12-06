"""Capturas de revisión visual de la Fase 1 a 1440 px y 390 px.

Uso:
    python scripts/visual_review.py

Requiere el servidor arrancado en http://127.0.0.1:8000 y Playwright con
Chromium instalado. Las imágenes se guardan en docs/screenshots/.
"""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright

BASE_URL = "http://127.0.0.1:8000"
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "docs" / "screenshots"

PAGES = [
    ("dashboard", "/dashboard"),
    ("inbox", "/inbox"),
    ("message", "/messages/MSG-1042"),
    ("categories", "/categories"),
    ("activity", "/activity"),
    ("settings", "/settings"),
    ("preflight", "/preflight"),
]

VIEWPORTS = {
    "desktop": {"width": 1440, "height": 900},
    "mobile": {"width": 390, "height": 844},
}


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for name, viewport in VIEWPORTS.items():
                page = browser.new_page(viewport=viewport, device_scale_factor=1)
                errors: list[str] = []
                page.on("pageerror", lambda exc, sink=errors: sink.append(str(exc)))
                page.on(
                    "console",
                    lambda msg, sink=errors: sink.append(msg.text) if msg.type == "error" else None,
                )

                for slug, path in PAGES:
                    page.goto(BASE_URL + path, wait_until="load")
                    page.wait_for_selector(".app-shell")
                    overflow = page.evaluate(
                        "() => document.documentElement.scrollWidth - window.innerWidth"
                    )
                    page.screenshot(path=str(OUTPUT_DIR / f"{slug}-{name}.png"), full_page=True)
                    print(f"{slug:10} {name:7} desbordamiento horizontal: {overflow}px")

                if errors:
                    print(f"Errores de consola en {name}: {errors}")
                else:
                    print(f"Sin errores de consola en {name}")
                page.close()
        finally:
            browser.close()

    print(f"Capturas guardadas en {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
