"""
Tests for strict Remote Dailies Sync: full-state late-joiner sync,
presenter -> follower mirroring (media, playback, scrub, color, annotations),
and strict follower transport lock.
"""
import types
from openreview.network.sync_engine import DailiesSyncEngine
from openreview.models.annotations import AnnotationStore, Stroke, ShapeType
from openreview.ui.main_window import MainWindow


def test_sync_engine_full_state_and_frame_strokes_signals(qtbot):
    eng = DailiesSyncEngine()
    eng._username = "Client1"
    eng._presenter = "Presenter1"
    eng._is_following = True

    full_states = []
    frame_strokes = []
    eng.remote_full_state_received.connect(full_states.append)
    eng.remote_frame_strokes_received.connect(lambda f, s: frame_strokes.append((f, s)))

    eng._handle_incoming_message({
        "type": "FULL_STATE",
        "sender": "Presenter1",
        "payload": {"media_path": "/shows/shot.exr", "playback": {"frame": 1020}},
    })
    assert len(full_states) == 1
    assert full_states[0]["media_path"] == "/shows/shot.exr"

    eng._handle_incoming_message({
        "type": "FRAME_STROKES",
        "sender": "Presenter1",
        "payload": {"frame": 1020, "strokes": [{"shape_type": "pen", "points": [[0.1, 0.1]]}]},
    })
    assert frame_strokes == [(1020, [{"shape_type": "pen", "points": [[0.1, 0.1]]}])]


def test_strict_follower_blocks_local_transport_and_applies_full_state(tmp_path):
    media_file = tmp_path / "shot_v01.exr"
    media_file.write_bytes(b"dummy")

    loaded_paths = []
    playback_calls = []
    color_calls = []
    scrub_calls = []

    store = AnnotationStore()
    fake_sync = types.SimpleNamespace(
        is_connected=True,
        is_presenter=False,
        is_following=True,
    )
    fake_clock = types.SimpleNamespace(
        current_frame=1001,
        is_playing=False,
        fps=24.0,
        shuttle_speed=1.0,
        in_frame=1001,
        out_frame=1100,
        set_in_out=lambda i, o: playback_calls.append(("in_out", i, o)),
        set_fps=lambda f: playback_calls.append(("fps", f)),
        set_shuttle_speed=lambda s: playback_calls.append(("shuttle", s)),
        set_frame=lambda f: playback_calls.append(("frame", f)),
        play=lambda: playback_calls.append(("play",)),
        pause=lambda: playback_calls.append(("pause",)),
        step_forward=lambda *a, **kw: scrub_calls.append("step"),
    )
    fake_win = types.SimpleNamespace(
        sync_engine=fake_sync,
        clock=fake_clock,
        annotation_store=store,
        _current_media_path=None,
        viewport=types.SimpleNamespace(update=lambda: None, saturation=1.0, color_grading=types.SimpleNamespace(saturation=1.0)),
        timeline=types.SimpleNamespace(update=lambda: None),
        top_bar=types.SimpleNamespace(
            set_exposure=lambda v: color_calls.append(("exp", v)),
            set_gamma=lambda v: color_calls.append(("gamma", v)),
            set_saturation=lambda v: color_calls.append(("sat", v)),
            set_channel_mode=lambda v: color_calls.append(("chan", v)),
            set_color_spaces=lambda i, v: color_calls.append(("cs", i, v)),
        ),
        statusBar=lambda: types.SimpleNamespace(showMessage=lambda *a, **kw: None),
        _load_path=lambda p: loaded_paths.append(p),
        _media_path_exists_locally=lambda p: MainWindow._media_path_exists_locally(fake_win, p),
        _is_strict_follower=lambda: MainWindow._is_strict_follower(fake_win),
        _on_remote_color=lambda p: MainWindow._on_remote_color(fake_win, p),
        _on_remote_playback=lambda p: MainWindow._on_remote_playback(fake_win, p),
    )

    # Strict follower blocks local viewport scrub
    MainWindow._on_viewport_scrub(fake_win, 5)
    assert scrub_calls == []

    # Applying FULL_STATE syncs media, annotations, color, and playback
    ann_src = AnnotationStore()
    ann_src.add_stroke(1015, Stroke(shape_type=ShapeType.PEN, points=[(0.2, 0.2), (0.5, 0.5)]))
    ann_src.set_frame_note(1015, "Fix edge")

    MainWindow._on_remote_full_state(fake_win, {
        "media_path": str(media_file),
        "annotations": ann_src.to_dict(),
        "color": {"exposure_ev": 1.5, "gamma": 1.2, "saturation": 0.8, "channel_mode": 1, "input_space": 2, "view_transform": 1},
        "playback": {"frame": 1015, "is_playing": True, "fps": 25.0, "shuttle_speed": 2.0, "in_frame": 1005, "out_frame": 1050},
    })

    assert loaded_paths == [str(media_file)]
    assert len(store.get_strokes(1015)) == 1
    assert store.get_frame_note(1015) == "Fix edge"
    assert ("exp", 1.5) in color_calls
    assert ("sat", 0.8) in color_calls
    assert ("frame", 1015) in playback_calls
    assert ("shuttle", 2.0) in playback_calls
    assert ("play",) in playback_calls


def test_sequence_pattern_exists_and_viewport_sync_with_frame_fallback(qtbot, tmp_path):
    import numpy as np
    from openreview.widgets.viewport import ViewportCanvas

    # 1. Sequence pattern check
    fake_win = types.SimpleNamespace()
    seq_pattern = str(tmp_path / "shot.####.exr")
    assert MainWindow._media_path_exists_locally(fake_win, seq_pattern) is True
    assert MainWindow._media_path_exists_locally(fake_win, str(tmp_path / "missing_dir" / "shot.####.exr")) is False

    # 2. Viewport transform sync + frame fallback
    vp_pres = ViewportCanvas()
    vp_follow = ViewportCanvas()
    qtbot.addWidget(vp_pres)
    qtbot.addWidget(vp_follow)
    vp_pres._image_a = np.full((64, 96, 4), 0.5, dtype=np.float32)

    streamed = []
    pres_win = types.SimpleNamespace(
        viewport=vp_pres,
        sync_engine=types.SimpleNamespace(
            is_connected=True,
            is_presenter=True,
            broadcast_frame_image=lambda f, b64, w, h: streamed.append((f, b64, w, h)),
        ),
        _suppress_sync_broadcast=False,
        _can_broadcast_presenter=lambda: True,
    )
    MainWindow._on_remote_frame_requested(pres_win, 1024)
    assert len(streamed) == 1
    f, b64, w, h = streamed[0]
    assert (f, w, h) == (1024, 96, 64)

    follow_win = types.SimpleNamespace(
        viewport=vp_follow,
        clock=types.SimpleNamespace(current_frame=1001),
        sync_engine=types.SimpleNamespace(is_following=True),
        _suppress_sync_broadcast=False,
    )
    MainWindow._on_remote_frame_image(follow_win, {"frame": f, "image_b64": b64, "width": w, "height": h})
    assert vp_follow._image_a is not None
    assert vp_follow.current_frame == 1024

    MainWindow._on_remote_viewport(follow_win, {
        "pan_x": 12.5,
        "pan_y": -8.0,
        "zoom": 2.5,
        "flip_x": True,
        "flip_y": False,
        "rotation": 90,
        "wipe_position": 0.35,
        "wipe_angle_deg": 45.0,
    })
    assert vp_follow._pan_x == 12.5
    assert vp_follow._pan_y == -8.0
    assert vp_follow._zoom == 2.5
    assert vp_follow.flip_x is True
    assert vp_follow.rotation == 90
    assert vp_follow.comparison_state.wipe_position == 0.35
    assert vp_follow.comparison_state.wipe_angle_deg == 45.0
