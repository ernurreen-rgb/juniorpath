from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path

from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.enum.text import PP_ALIGN


def open_file(path: Path) -> None:
    system = platform.system()
    try:
        if system == "Windows":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif system == "Darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
    except Exception as e:
        print(f"Не удалось открыть файл автоматически: {e}")


def add_textbox(slide, left, top, width, height, text: str, font_size: int = 28) -> None:
    textbox = slide.shapes.add_textbox(left, top, width, height)
    text_frame = textbox.text_frame
    text_frame.clear()

    p = text_frame.paragraphs[0]
    run = p.add_run()
    run.text = text
    run.font.size = Pt(font_size)
    run.font.name = "Cambria Math"  # лучший вариант для математики в Office
    p.alignment = PP_ALIGN.LEFT


def main() -> None:
    output_path = Path("math_unicode_demo.pptx")

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])  # пустой слайд

    # Заголовок
    add_textbox(
        slide,
        Inches(0.6),
        Inches(0.4),
        Inches(8.0),
        Inches(0.8),
        "Математикалық өрнек:",
        font_size=24,
    )

    # Формула
    formula_text = "𝑥₅ + 𝑥²"

    add_textbox(
        slide,
        Inches(1.0),
        Inches(1.5),
        Inches(8.0),
        Inches(1.2),
        formula_text,
        font_size=32,
    )

    prs.save(output_path)
    print(f"Файл сохранен: {output_path.resolve()}")

    open_file(output_path)


if __name__ == "__main__":
    main()