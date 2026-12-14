"""Скрипт для автоматического повышения версии и обновления CHANGELOG.md."""
import argparse
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION_FILE = ROOT / "version.py"
CHANGELOG_FILE = ROOT / "CHANGELOG.md"


def read_version() -> str:
    content = VERSION_FILE.read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', content)
    if not match:
        raise RuntimeError("Не удалось найти __version__ в version.py")
    return match.group(1)


def bump_version(current: str, part: str) -> str:
    major, minor, patch = map(int, current.split("."))
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    if part == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"Неизвестная часть версии: {part}")


def update_version_file(new_version: str) -> None:
    content = VERSION_FILE.read_text(encoding="utf-8")
    new_content = re.sub(
        r'(__version__\s*=\s*)"[^"]+"',
        rf'\1"{new_version}"',
        content,
    )
    VERSION_FILE.write_text(new_content, encoding="utf-8")


def update_changelog(new_version: str, message: str) -> None:
    content = CHANGELOG_FILE.read_text(encoding="utf-8")
    today = date.today().isoformat()

    # Формируем новую секцию релиза
    release_section = (
        f"## [{new_version}] — {today}\n\n"
        f"### Changed\n"
        f"- {message}\n\n"
    )

    # Вставляем после заголовка или после [Unreleased], если он есть
    unreleased_pattern = r"(## \[Unreleased\][\s\S]*?)(?=## \[\d)"
    if re.search(unreleased_pattern, content):
        # Если есть Unreleased, переносим его содержимое в новый релиз
        # Но для простоты просто вставим новую секцию перед первым числовым релизом
        pass

    # Простая стратегия: вставить сразу после "# Changelog\n\n"
    header_match = re.match(r"(# Changelog\s*\n+)", content)
    if header_match:
        insert_pos = header_match.end()
        new_content = content[:insert_pos] + release_section + content[insert_pos:]
    else:
        new_content = f"# Changelog\n\n{release_section}{content}"

    CHANGELOG_FILE.write_text(new_content, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Bump project version")
    parser.add_argument(
        "part",
        choices=["major", "minor", "patch"],
        help="Какую часть версии повысить",
    )
    parser.add_argument(
        "-m", "--message",
        required=True,
        help="Описание изменений для CHANGELOG",
    )
    args = parser.parse_args()

    current = read_version()
    new_version = bump_version(current, args.part)

    print(f"Версия: {current} → {new_version}")

    update_version_file(new_version)
    update_changelog(new_version, args.message)

    print("Файлы обновлены:")
    print(f"  - {VERSION_FILE.relative_to(ROOT)}")
    print(f"  - {CHANGELOG_FILE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())