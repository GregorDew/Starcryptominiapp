"""
Скрипт распаковки .pptx презентаций и .md конспектов в закрытое хранилище data/courses_storage/.
"""
import json
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from config import (
    BASE_DIR,
    COURSES_STORAGE_DIR,
    PRICE_BASIC_COURSE,
    PRICE_PRO_COURSE,
)


def _natural_slide_sort_key(filename: str) -> int:
    m = re.search(r"slide(\d+)\.xml$", filename)
    return int(m.group(1)) if m else 0


def extract_pptx_images(pptx_path: Path, out_images_dir: Path) -> list[str]:
    """Извлекает изображения слайдов в точном порядке slide1..slideN."""
    out_images_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[str] = []

    with zipfile.ZipFile(pptx_path, "r") as z:
        slide_files = sorted(
            [
                f
                for f in z.namelist()
                if re.match(r"^ppt/slides/slide\d+\.xml$", f)
            ],
            key=_natural_slide_sort_key,
        )

        for idx, slide_xml_path in enumerate(slide_files, start=1):
            slide_name = Path(slide_xml_path).name
            rels_path = f"ppt/slides/_rels/{slide_name}.rels"
            target_image = None

            if rels_path in z.namelist():
                rels_root = ET.fromstring(z.read(rels_path))
                for rel in rels_root:
                    rel_type = rel.attrib.get("Type", "")
                    if rel_type.endswith("/image"):
                        target = rel.attrib.get("Target", "")
                        # Target обычно ../media/image1.png
                        norm = target.replace("../", "ppt/")
                        if norm in z.namelist():
                            target_image = norm
                            break

            # Фоллбэк, если связь не найдена напрямую
            if not target_image:
                guess = f"ppt/media/image{idx}.png"
                if guess in z.namelist():
                    target_image = guess

            if target_image:
                ext = Path(target_image).suffix.lower() or ".png"
                out_name = f"slide_{idx:03d}{ext}"
                out_file = out_images_dir / out_name
                out_file.write_bytes(z.read(target_image))
                extracted.append(out_name)

    return extracted


def parse_basic_md(md_path: Path) -> list[dict[str, Any]]:
    """Парсит 01_Baza_Krypto_Svichky_ta_Birzhi.md на 22 раздела."""
    text = md_path.read_text(encoding="utf-8")
    # Разделяем по заголовкам "## Розділ X."
    parts = re.split(r"(?m)^##\s+(Розділ\s+\d+\..*)$", text)
    sections: list[dict[str, Any]] = []

    # parts[0] — общий заголовок, далее пары (заголовок, тело)
    for i in range(1, len(parts), 2):
        raw_title = parts[i].strip()
        body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        # Убираем разделители --- в конце
        body = re.sub(r"\n---\s*$", "", body).strip()

        sec_num_match = re.match(r"Розділ\s+(\d+)\.\s*(.*)", raw_title)
        sec_num = int(sec_num_match.group(1)) if sec_num_match else (len(sections) + 1)
        clean_title = sec_num_match.group(2).strip() if sec_num_match else raw_title
        if not clean_title:
            clean_title = f"Розділ {sec_num}"

        sections.append(
            {
                "index": sec_num,
                "module": "Базовий модуль",
                "title": f"Розділ {sec_num}. {clean_title}" if clean_title != f"Розділ {sec_num}" else clean_title,
                "content": body,
            }
        )
    return sections


def parse_pro_md(md_path: Path) -> list[dict[str, Any]]:
    """Парсит 02_Rozshyrenyi_Kurs_Analiz_Rynku.md на модули и 64 урока."""
    text = md_path.read_text(encoding="utf-8")
    lines = text.splitlines()

    lessons: list[dict[str, Any]] = []
    current_module = "Модуль 1"
    current_lesson: dict[str, Any] | None = None
    buffer: list[str] = []

    def _flush():
        if current_lesson is not None:
            body = "\n".join(buffer).strip()
            body = re.sub(r"\n---\s*$", "", body).strip()
            current_lesson["content"] = body
            lessons.append(current_lesson)

    for line in lines:
        mod_match = re.match(r"^##\s+(МОДУЛЬ\s+\d+\..+)$", line.strip())
        les_match = re.match(r"^###\s+(Урок\s+\d+\..+)$", line.strip())

        if mod_match:
            _flush()
            current_lesson = None
            buffer = []
            current_module = mod_match.group(1).strip()
        elif les_match:
            _flush()
            buffer = []
            title = les_match.group(1).strip()
            num_m = re.match(r"Урок\s+(\d+)\.", title)
            idx = int(num_m.group(1)) if num_m else (len(lessons) + 1)
            current_lesson = {
                "index": idx,
                "module": current_module,
                "title": title,
                "content": "",
            }
        else:
            if current_lesson is not None:
                buffer.append(line)

    _flush()
    return lessons


def build_course_package(
    course_id: str,
    title: str,
    subtitle: str,
    description: str,
    category: str,
    price_stars: int,
    pptx_filename: str,
    md_filename: str,
    parser_type: str,
) -> dict[str, Any]:
    course_dir = COURSES_STORAGE_DIR / course_id
    slides_dir = course_dir / "slides"
    pptx_path = BASE_DIR / pptx_filename
    md_path = BASE_DIR / md_filename

    if not pptx_path.exists():
        raise FileNotFoundError(f"Не найден файл презентации: {pptx_path}")
    if not md_path.exists():
        raise FileNotFoundError(f"Не найден файл конспекта: {md_path}")

    images = extract_pptx_images(pptx_path, slides_dir)
    if parser_type == "basic":
        lessons = parse_basic_md(md_path)
    else:
        lessons = parse_pro_md(md_path)

    total_slides = len(images)
    total_lessons = len(lessons)

    slides_meta: list[dict[str, Any]] = []
    for s_idx, img_name in enumerate(images, start=1):
        if parser_type == "basic" and s_idx <= total_lessons:
            les = lessons[s_idx - 1]
        elif total_lessons > 0:
            # Равномерное сопоставление 204 слайдов к 64 урокам
            les_idx = min(
                total_lessons - 1,
                int((s_idx - 1) * total_lessons / max(total_slides, 1)),
            )
            les = lessons[les_idx]
        else:
            les = {"module": title, "title": f"Слайд {s_idx}", "content": ""}

        slides_meta.append(
            {
                "slide_num": s_idx,
                "image": img_name,
                "module": les["module"],
                "lesson_title": les["title"],
                "lesson_content": les["content"],
            }
        )

    course_data = {
        "id": course_id,
        "title": title,
        "subtitle": subtitle,
        "description": description,
        "category": category,
        "price_stars": price_stars,
        "status": "active",
        "total_slides": total_slides,
        "total_lessons": total_lessons,
        "demo_slides": 2,
        "slides": slides_meta,
    }
    (course_dir / "course_data.json").write_text(
        json.dumps(course_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return {
        "id": course_id,
        "title": title,
        "subtitle": subtitle,
        "description": description,
        "category": category,
        "price_stars": price_stars,
        "status": "active",
        "total_slides": total_slides,
        "total_lessons": total_lessons,
        "demo_slides": 2,
    }


def main():
    print("Распаковка курсов в защищенное хранилище...")
    basic_meta = build_course_package(
        course_id="course_basic",
        title="Базовий курс: Крипто-Старт",
        subtitle="22 слайди + 22 детальні розділи для початківців",
        description=(
            "Покроковий старт з нуля з телефона: блокчейн, криптогаманці та сід-фраза, "
            "безпека 2FA, реєстрація на Bitget/Bybit/Binance, купівля USDT, читання японських свічок, "
            "робота зі спотом, ф'ючерсами та TP/SL."
        ),
        category="База",
        price_stars=PRICE_BASIC_COURSE,
        pptx_filename="01_Prezentaciya_Baza_Krypto.pptx",
        md_filename="01_Baza_Krypto_Svichky_ta_Birzhi.md",
        parser_type="basic",
    )
    print(f"  [OK] {basic_meta['id']}: {basic_meta['total_slides']} слайдов, {basic_meta['total_lessons']} разделов")

    pro_meta = build_course_package(
        course_id="course_pro",
        title="Продвинутий курс: PRO-Аналіз Ринку",
        subtitle="204 слайди • 10 модулів • 64 уроки",
        description=(
            "Глибока система трейдингу: налаштування TradingView, класичний ТА, Price Action, "
            "Smart Money (ліквідність, ордер-блоки, FVG), обсяги, ризик-менеджмент, DeFi, "
            "токеноміка, AML та Топ-10 світових новинних ресурсів."
        ),
        category="PRO",
        price_stars=PRICE_PRO_COURSE,
        pptx_filename="02_Prezentaciya_Rozshyrenyi_Kurs.pptx",
        md_filename="02_Rozshyrenyi_Kurs_Analiz_Rynku.md",
        parser_type="pro",
    )
    print(f"  [OK] {pro_meta['id']}: {pro_meta['total_slides']} слайдов, {pro_meta['total_lessons']} уроков")

    # Задел под будущие курсы (витрина легко расширяется)
    future_courses = [
        {
            "id": "course_defi_airdrops",
            "title": "DeFi, Web3 та Полювання на Airdrops",
            "subtitle": "Скоро у каталозі • Новий курс",
            "description": "Робота з DEX, пулами ліквідності, Layer-2 мережами та стратегіями отримання ретродропів.",
            "category": "DeFi",
            "price_stars": 0,
            "status": "coming_soon",
            "total_slides": 0,
            "total_lessons": 0,
            "demo_slides": 0,
        },
        {
            "id": "course_security_aml",
            "title": "Крипто-Безпека, AML та Податки",
            "subtitle": "Скоро у каталозі • Новий курс",
            "description": "Глибокий розбір перевірки чистоти монет, апаратних гаманців та легального виведення коштів.",
            "category": "Безпека",
            "price_stars": 0,
            "status": "coming_soon",
            "total_slides": 0,
            "total_lessons": 0,
            "demo_slides": 0,
        },
    ]

    manifest = [basic_meta, pro_meta, *future_courses]
    (COURSES_STORAGE_DIR / "courses_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print("Готово! Манифест сохранен в data/courses_storage/courses_manifest.json")


if __name__ == "__main__":
    main()
