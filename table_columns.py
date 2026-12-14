"""Column metadata shared by the WebView2 bridge and UI tests."""
from typing import Any, Dict, List

COLUMN_LABELS: Dict[str, str] = {
    "preview": "Превью",
    "title": "Название",
    "channel": "Канал",
    "extra": "Дополнительно",
    "extra_short": "Дополнительно сокр.",
    "quality": "Качество / Аудио",
    "status": "Статус",
    "queue": "Очередь",
    "subtitles": "Субтитры",
    "progress": "Прогресс",
}

COLUMN_DEFAULT_VISIBILITY: Dict[str, bool] = {"extra_short": False}
DEFAULT_COLUMNS: List[Dict[str, Any]] = [
    {"id": column_id,
     "visible": COLUMN_DEFAULT_VISIBILITY.get(column_id, True)}
    for column_id in COLUMN_LABELS
]


def normalize_columns(columns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Merge stored columns with canonical ids, order and visibility defaults."""
    result: List[Dict[str, Any]] = []
    seen = set()
    for column in columns or []:
        if not isinstance(column, dict):
            continue
        column_id = column.get("id")
        if column_id not in COLUMN_LABELS or column_id in seen:
            continue
        seen.add(column_id)
        result.append({"id": column_id,
                       "visible": bool(column.get("visible", True))})
    canonical = list(COLUMN_LABELS)
    for index, column_id in enumerate(canonical):
        if column_id in seen:
            continue
        slot = 0
        for previous in reversed(canonical[:index]):
            if previous in seen:
                slot = next(i for i, item in enumerate(result)
                            if item["id"] == previous) + 1
                break
        result.insert(slot, {
            "id": column_id,
            "visible": COLUMN_DEFAULT_VISIBILITY.get(column_id, True),
        })
        seen.add(column_id)
    return result
