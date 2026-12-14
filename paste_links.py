"""Разбор текста буфера обмена на ссылки YouTube."""
from downloader import NotAVideoUrlError, validate_video_url

MAX_MULTI_PASTE = 50


def _strip_link_token(token: str) -> str:
    """Срезать обёртки списка (кавычки, скобки, «<>») и хвостовую пунктуацию."""
    return token.strip(" \t\r\n<>\"'«»()[]{},;.")


def parse_paste_links(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Разобрать текст буфера на ссылки YouTube.

    Возвращает список пар (url, video_id) без повторов по video_id и список
    link-like токенов, не являющихся ссылкой на видео. Мусор без «://» и не
    «www.» (нумерация, заголовки) молча игнорируется — счётчик не пугает.
    """
    seen: set[str] = set()
    links: list[tuple[str, str]] = []
    invalid: list[str] = []
    for raw in (text or "").split():
        token = _strip_link_token(raw)
        if not token:
            continue
        try:
            video_id = validate_video_url(token)
        except NotAVideoUrlError:
            if "://" in token or token.lower().startswith("www."):
                if token not in invalid:
                    invalid.append(token)
            continue
        if video_id in seen:
            continue
        seen.add(video_id)
        links.append((token, video_id))
    return links, invalid
