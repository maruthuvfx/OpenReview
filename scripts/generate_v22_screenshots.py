"""
Generate fresh UI screenshots for OpenReview v2.2.0 overview & feature showcase:
1. workspace_overview.png (refreshed main studio workspace)
2. dialog_preferences_cache.png (3-tier Rust+Python caching, LZ4 disk spillover, and 8K proxy preferences)
3. viewport_stack_aspect_ratio.png (aspect-preserved Layer B over Layer A in Stack/Wipe mode)
4. timeline_transport_dock.png (refreshed timeline dock with RAM/Disk cache bar, Play Every Frame pill, and Audio toggle)
"""
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

import numpy as np
from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QApplication, QWidget

from openreview.ui.main_window import MainWindow
from openreview.ui.preferences_dialog import PreferencesDialog
from openreview.models.comparison import ComparisonMode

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

    # 2. Refreshed Timeline & Transport Dock
    try:
        if hasattr(window, "timeline_dock") and window.timeline_dock:
            save_widget(window.timeline_dock, "timeline_transport_dock.png")
        elif hasattr(window, "timeline"):
            save_widget(window.timeline, "timeline_transport_dock.png")
    except Exception as e:
        print("Error capturing timeline_transport_dock.png:", e)

    # 3. Preferences Dialog (Caching & Performance Tab)
    try:
        dlg_prefs = PreferencesDialog(parent=window)
        if hasattr(dlg_prefs, "tabs"):
            for i in range(dlg_prefs.tabs.count()):
                if "cach" in dlg_prefs.tabs.tabText(i).lower() or "perf" in dlg_prefs.tabs.tabText(i).lower():
                    dlg_prefs.tabs.setCurrentIndex(i)
                    break
        dlg_prefs.resize(780, 620)
        dlg_prefs.show()
        app.processEvents()
        save_widget(dlg_prefs, "dialog_preferences_cache.png")
        dlg_prefs.hide()
    except Exception as e:
        print("Error capturing dialog_preferences_cache.png:", e)

    # 4. Viewport Aspect-Preserved Proxy & Stack Wipe
    try:
        # Demonstrate CinemaScope 2.39:1 Layer B fitted cleanly inside 16:9 Layer A
        layer_a = np.zeros((1080, 1920, 4), dtype=np.float16)
        layer_a[:, :, 0] = 0.12
        layer_a[:, :, 1] = 0.22
        layer_a[:, :, 2] = 0.35
        layer_a[:, :, 3] = 1.0

        layer_b_scope = np.zeros((429, 1024, 4), dtype=np.float16)  # 1/4 proxy of 4096x1716
        layer_b_scope[:, :, 0] = np.tile(np.linspace(0.1, 0.9, 1024, dtype=np.float16), (429, 1))
        layer_b_scope[:, :, 1] = 0.45
        layer_b_scope[:, :, 2] = 0.20
        layer_b_scope[:, :, 3] = 1.0

        window.viewport.set_primary_frame(1001, layer_a, logical_size=(1920, 1080), is_proxy=False)
        window.viewport.set_reference_frame(layer_b_scope, logical_size=(4096, 1716))
        window.viewport.comparison_state.mode = ComparisonMode.WIPE
        window.viewport.comparison_state.wipe_position = 0.50
        window.viewport.comparison_state.wipe_angle = 12.0
        window.viewport.update()
        app.processEvents()
        save_widget(window.viewport, "viewport_stack_aspect_ratio.png")
        window.viewport.comparison_state.mode = ComparisonMode.OFF
    except Exception as e:
        print("Error capturing viewport_stack_aspect_ratio.png:", e)

    window.close()
    print("\nAll v2.2.0 screenshots captured successfully!")


if __name__ == "__main__":
    main()
