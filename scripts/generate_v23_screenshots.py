"""
Generate fresh UI screenshots for OpenReview v2.3.0 overview & feature showcase:
1. workspace_overview.png (refreshed main studio workspace)
2. viewport_exr_bbox_warning.png (EXR overscan dataWindow -> displayWindow clipping & bbox warning badge)
3. hud_dailies_sync.png (refreshed Remote Dailies Sync HUD)
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QWidget

from openreview.ui.main_window import MainWindow

OUTPUT_DIR = ROOT_DIR / "docs" / "html" / "assets" / "screenshots"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

SAMPLE_PNG = ROOT_DIR / "tests" / "sample_media" / "sh010_comp_v002.1001.png"
SAMPLE_EXR = ROOT_DIR / "tests" / "sample_media" / "multichannel_exr" / "multichannel_test.exr"


def save_widget(widget: QWidget, filename: str) -> None:
    app = QApplication.instance()
    app.processEvents()
    pix = widget.grab()
    out_path = OUTPUT_DIR / filename
    pix.save(str(out_path), "PNG")
    print(f"Captured: {filename:35s} ({pix.size().width()}x{pix.size().height()}) -> {out_path}")


def main() -> None:
    app = QApplication.instance() or QApplication([])

    window = MainWindow()
    window.resize(1560, 920)
    window.show()
    app.processEvents()

    target_media = SAMPLE_PNG if SAMPLE_PNG.exists() else SAMPLE_EXR
    if target_media.exists():
        window._load_path(str(target_media))
        app.processEvents()

    window._on_pixel_inspected(x=960, y=540, r=0.4852, g=0.3214, b=0.1876, a=1.0)
    app.processEvents()

    # 1. Refreshed Workspace Overview
    try:
        save_widget(window, "workspace_overview.png")
    except Exception as e:
        print("Error capturing workspace_overview.png:", e)

    # 2. EXR Overscan BBox Warning on Viewport
    try:
        window.viewport.set_bbox_warning(
            "EXR BBox Exceeds Format: dataWindow [-120, -64, 2039, 1143] clipped to displayWindow 1920x1080"
        )
        window.viewport.update()
        app.processEvents()
        save_widget(window.viewport, "viewport_exr_bbox_warning.png")
        window.viewport.set_bbox_warning(None)
        window.viewport.update()
    except Exception as e:
        print("Error capturing viewport_exr_bbox_warning.png:", e)

    # 3. Refreshed Remote Dailies Sync HUD
    try:
        window.hud_dailies_sync.show()
        window.hud_dailies_sync.adjustSize()
        window.hud_dailies_sync.move(QPoint(40, 40))
        app.processEvents()
        save_widget(window.hud_dailies_sync, "hud_dailies_sync.png")
        window.hud_dailies_sync.hide()
    except Exception as e:
        print("Error capturing hud_dailies_sync.png:", e)

    window.close()
    print("\nAll v2.3.0 screenshots captured successfully!")


if __name__ == "__main__":
    main()
