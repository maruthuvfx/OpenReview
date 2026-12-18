"""
Tests for EXR dataWindow -> displayWindow clipping and viewport bounding-box warning.
"""
import numpy as np

from openreview.core.image_io import conform_exr_to_display_window, has_exr_bbox_overflow
from openreview.widgets.viewport import ViewportCanvas


def test_conform_exr_clips_overscan_data_window_to_display_window():
    # Format (displayWindow): 10x8 at [0..9, 0..7]
    disp = (0, 0, 9, 7)
    # Bounding Box (dataWindow): 14x12 at [-2..11, -2..9] (overscan by 2px on all sides)
    dw = (-2, -2, 11, 9)
    assert has_exr_bbox_overflow(dw, disp) is True

    arr = np.zeros((12, 14, 4), dtype=np.float32)
    # Mark pixel corresponding to displayWindow (0, 0) -> dataWindow index (2, 2)
    arr[2, 2, :] = [0.25, 0.5, 0.75, 1.0]
    # Mark pixel corresponding to displayWindow (9, 7) -> dataWindow index (9, 11)
    arr[9, 11, :] = [0.9, 0.8, 0.7, 1.0]

    conformed = conform_exr_to_display_window(arr, dw, disp)
    assert conformed.shape == (8, 10, 4)
    assert np.allclose(conformed[0, 0], [0.25, 0.5, 0.75, 1.0])
    assert np.allclose(conformed[7, 9], [0.9, 0.8, 0.7, 1.0])


def test_conform_exr_pads_smaller_data_window_into_display_window():
    disp = (0, 0, 9, 9)  # 10x10
    dw = (3, 4, 6, 7)    # 4x4 inside displayWindow
    assert has_exr_bbox_overflow(dw, disp) is False

    arr = np.ones((4, 4, 4), dtype=np.float32) * 0.6
    conformed = conform_exr_to_display_window(arr, dw, disp)
    assert conformed.shape == (10, 10, 4)
    assert np.allclose(conformed[4, 3], [0.6, 0.6, 0.6, 0.6])
    assert np.allclose(conformed[0, 0], [0.0, 0.0, 0.0, 0.0])


def test_viewport_bbox_warning_set_and_clear(qtbot):
    vp = ViewportCanvas()
    qtbot.addWidget(vp)
    assert vp._bbox_warning_message is None

    vp.set_bbox_warning("BBox Warning: DataWindow (2200x1200) exceeds Format (1920x1080) — Clipped")
    assert vp._bbox_warning_message is not None and "BBox Warning" in vp._bbox_warning_message

    vp.set_bbox_warning(None)
    assert vp._bbox_warning_message is None
