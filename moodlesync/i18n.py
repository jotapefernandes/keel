"""Idioma das mensagens: tr(portugues, ingles)."""
_LANGUAGE = ["pt"]


def set_language(language: str) -> None:
    _LANGUAGE[0] = "en" if language == "en" else "pt"


def tr(pt: str, en: str) -> str:
    return en if _LANGUAGE[0] == "en" else pt
