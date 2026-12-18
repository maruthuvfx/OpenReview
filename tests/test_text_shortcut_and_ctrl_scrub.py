"""
Tests for 'T' text annotation shortcut and Ctrl+Click+Drag viewport scrubbing.
"""
from PySide6.QtCore import Qt, QPoint
from PySide6.QtGui import QMouseEvent

from openreview.core.shortcuts import ShortcutManager
from openreview.widgets.markup_tools import MarkupToolPalette, ShapeType
from openreview.widgets.viewport import ViewportCanvas


def test_t_shortcut_registered_and_toggles_text_tool(qtbot):
    sm = ShortcutManager()
    act = sm.get_action("annot.toggle_text")
    assert act is not None and act.default_shortcut == "T"

    palette = MarkupToolPalette()
    qtbot.addWidget(palette)
    assert not palette.isVisible()

    # First toggle activates ShapeType.TEXT without changing visibility
    palette.toggle_text()
    assert palette._current_tool == ShapeType.TEXT
    assert palette.btn_text.isChecked()
    assert not palette.isVisible()

    # Second toggle returns to Select/None
    palette.toggle_text()
    assert palette._current_tool is None
    assert palette.btn_select.isChecked()


def _make_mouse_event(etype, pos: QPoint, button, buttons, modifiers):
    return QMouseEvent(etype, pos, pos, button, buttons, modifiers)


def test_viewport_scrub_requires_ctrl_click_drag(qtbot):
    vp = ViewportCanvas()
    qtbot.addWidget(vp)
    vp.resize(800, 600)

    scrubs = []
    play_toggles = []
    vp.scrub_requested.connect(scrubs.append)
    vp.play_pause_requested.connect(lambda: play_toggles.append(True))

    # 1. Plain Left Click + Drag (no Ctrl) -> must NOT scrub
    vp.mousePressEvent(_make_mouse_event(QMouseEvent.Type.MouseButtonPress, QPoint(100, 100), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    vp.mouseMoveEvent(_make_mouse_event(QMouseEvent.Type.MouseMove, QPoint(160, 100), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    vp.mouseReleaseEvent(_make_mouse_event(QMouseEvent.Type.MouseButtonRelease, QPoint(160, 100), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert scrubs == []
    assert play_toggles == []  # Dragged >= 4px so not a single-click play/pause

    # 2. Plain Left Click without drag -> toggles play/pause
    vp.mousePressEvent(_make_mouse_event(QMouseEvent.Type.MouseButtonPress, QPoint(100, 100), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    vp.mouseReleaseEvent(_make_mouse_event(QMouseEvent.Type.MouseButtonRelease, QPoint(101, 100), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert play_toggles == [True]
    assert scrubs == []

    # 3. Ctrl + Left Click + Drag -> scrubs timeline
    vp.mousePressEvent(_make_mouse_event(QMouseEvent.Type.MouseButtonPress, QPoint(100, 100), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier))
    vp.mouseMoveEvent(_make_mouse_event(QMouseEvent.Type.MouseMove, QPoint(160, 100), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier))
    vp.mouseReleaseEvent(_make_mouse_event(QMouseEvent.Type.MouseButtonRelease, QPoint(160, 100), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier))
    assert len(scrubs) >= 1 and sum(scrubs) > 0


def test_text_editor_commit_and_cancel_switch_to_select_mode(qtbot):
    vp = ViewportCanvas()
    palette = MarkupToolPalette()
    qtbot.addWidget(vp)
    qtbot.addWidget(palette)
    vp.resize(400, 300)

    palette.tool_changed.connect(vp.set_draw_tool)
    vp.draw_tool_changed.connect(palette.select_tool)

    # Activate text tool and spawn editor
    palette.toggle_text()
    assert vp._active_draw_tool == ShapeType.TEXT
    vp.spawn_text_editor(QPoint(50, 50))
    vp._text_editor.setPlainText("Review note")
    vp._text_editor.commit()

    assert vp._active_draw_tool is None
    assert palette._current_tool is None
    assert palette.btn_select.isChecked()

    # Reactivate text tool and cancel via Escape/cancel()
    palette.toggle_text()
    assert vp._active_draw_tool == ShapeType.TEXT
    vp.spawn_text_editor(QPoint(50, 50))
    vp._text_editor.cancel()

    assert vp._active_draw_tool is None
    assert palette._current_tool is None
    assert palette.btn_select.isChecked()
