"""Texts and locales owned by Python: components follow a translated ``State``.

Run: uv run python examples/patterns/texts_i18n.py

Each locale is a plain dictionary (here in the file; a JSON file per language
works the same). ``translate`` looks a key up in the current locale, falls back
to the default locale, and as a last resort returns the key itself, so a missing
translation never breaks the page. Components bind their ``text`` to the locale
``State``; switching the locale re-renders them through the normal patch
channel, without reloading the page.
"""

from __future__ import annotations

from typing import Any

from neutralino import ui

DEFAULT_LOCALE = "en"
CATALOGUES: dict[str, dict[str, str]] = {
    "en": {
        "title": "Welcome",
        "greeting": "Hello, {name}!",
        "items": "You have {count} new messages",
        "only_english": "This sentence exists only in English",
    },
    "de": {
        "title": "Willkommen",
        "greeting": "Hallo, {name}!",
        "items": "Du hast {count} neue Nachrichten",
    },
    "fr": {"title": "Bienvenue", "greeting": "Bonjour, {name} !"},
}


def translate(locale: str, key: str, **values: Any) -> str:
    """``key`` in ``locale``, else in the default locale, else the key itself."""
    text = CATALOGUES.get(locale, {}).get(key) or CATALOGUES[DEFAULT_LOCALE].get(key) or key
    try:
        return text.format(**values)
    except (KeyError, IndexError):  # a missing placeholder shows the raw text
        return text


def build(app: ui.Application | ui.AsyncApplication) -> dict[str, Any]:
    locale: ui.State[str] = ui.State(DEFAULT_LOCALE)

    def t(key: str, **values: Any) -> str:
        return translate(locale.value, key, **values)

    with app.page("/"), ui.Stack(gap="sm"):
        title = ui.Title(order=3)
        greeting = ui.Text()
        items = ui.Text()
        english_only = ui.Text()
        missing = ui.Text()
        picker = ui.SegmentedControl(
            data=list(CATALOGUES),
            value=DEFAULT_LOCALE,
            on_change=lambda ev: locale.set(str(ev.value)),
        )
        # Each text follows the locale state; nothing else touches them.
        locale.bind(title, "text", lambda _: t("title"))
        locale.bind(greeting, "text", lambda _: t("greeting", name="Ada"))
        locale.bind(items, "text", lambda _: t("items", count=3))
        locale.bind(english_only, "text", lambda _: t("only_english"))
        locale.bind(missing, "text", lambda _: t("no.such.key"))
    return {
        "locale": locale, "t": t, "title": title, "greeting": greeting, "items": items,
        "english_only": english_only, "missing": missing, "picker": picker,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(title="Texts and locales", width=460, height=340)
    build(app)
    app.run()


if __name__ == "__main__":
    main()
