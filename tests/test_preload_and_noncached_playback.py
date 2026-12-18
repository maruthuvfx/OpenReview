"""
Tests for continuous preloading (RAM + SSD spill, multi-source views) and
non-cached timeline region playback viewer updates.
"""
import types
import numpy as np
from PySide6.QtCore import QCoreApplication

from openreview.core.cache import RingBufferCache, CacheMode
from openreview.core.reader import ReaderEngine


class _DummyReader:
    width = 256
    height = 256

    def __init__(self, fill_value: float = 0.5):
        self.fill_value = fill_value

    def read_frame(self, frame: int):
        arr = np.full((256, 256, 4), self.fill_value, dtype=np.float16)
        arr[0, 0, 0] = float(frame % 100)
        return arr


def _pump_events(qtbot, condition_fn, timeout_ms: int = 3000):
    qtbot.waitUntil(condition_fn, timeout=timeout_ms)


def test_play_ahead_preloads_full_active_scope_into_ram_and_ssd(qtbot, tmp_path):
    cache = RingBufferCache(
        max_memory_mb=1.0,  # ~2 frames fit in RAM -> forces SSD spill
        lookahead_frames=3,
        lookbehind_frames=1,
        mode=CacheMode.PLAY_AHEAD,
        enable_disk_cache=True,
        max_disk_mb=50.0,
        disk_cache_dir=str(tmp_path),
    )
    engine = ReaderEngine(reader=None, cache=cache)
    engine._rust_engine = None  # Exercise Python prefetch path deterministically
    cache.should_use_auto_proxy = lambda *a, **kw: 1  # Keep full-res so RAM spills to SSD
    reader = _DummyReader()
    cache.set_active_source("src_1")

    def resolver(tf: int):
        return [("src_1", tf, reader)]

    # Start prefetch at frame 10 across range [1, 20]
    engine.request_prefetch(1, 20, current_frame=10, resolver_fn=resolver, max_batch=5)

    def all_cached():
        QCoreApplication.processEvents()
        return all(cache.has_source_frame("src_1", f) for f in range(1, 21))

    _pump_events(qtbot, all_cached, timeout_ms=4000)
    assert all(cache.has_source_frame("src_1", f) for f in range(1, 21))
    # Verify frames spilled to SSD disk cache when RAM filled up
    assert cache.get_disk_memory_stats()[0] > 0.0
    engine.cancel_pending()


def test_multi_source_resolver_preloads_all_layers(qtbot):
    cache = RingBufferCache(
        max_memory_mb=32.0,
        mode=CacheMode.REGION,
        enable_disk_cache=False,
    )
    engine = ReaderEngine(reader=None, cache=cache)
    engine._rust_engine = None
    reader_a = _DummyReader(0.25)
    reader_b = _DummyReader(0.75)

    # Pre-populate source A so single-source quick-exit would have falsely returned early
    cache.set_active_source("layer_a")
    for f in range(1, 6):
        cache.put_source_frame("layer_a", f, reader_a.read_frame(f))

    def stack_resolver(tf: int):
        return [("layer_a", tf, reader_a), ("layer_b", tf, reader_b)]

    engine.request_prefetch(1, 5, in_frame=1, out_frame=5, current_frame=1, resolver_fn=stack_resolver, max_batch=10)

    def layer_b_cached():
        QCoreApplication.processEvents()
        return all(cache.has_source_frame("layer_b", f) for f in range(1, 6))

    _pump_events(qtbot, layer_b_cached, timeout_ms=3000)
    assert all(cache.has_source_frame("layer_b", f) for f in range(1, 6))
    engine.cancel_pending()


def test_resume_prefetch_continues_last_prefetch(qtbot):
    cache = RingBufferCache(max_memory_mb=32.0, mode=CacheMode.REGION, enable_disk_cache=False)
    engine = ReaderEngine(reader=None, cache=cache)
    engine._rust_engine = None
    reader = _DummyReader()
    cache.set_active_source("src_resume")

    def resolver(tf: int):
        return [("src_resume", tf, reader)]

    engine.request_prefetch(1, 10, in_frame=1, out_frame=10, current_frame=1, resolver_fn=resolver, max_batch=2)
    engine.pause_prefetch()
    engine.resume_prefetch()

    def all_cached():
        QCoreApplication.processEvents()
        return all(cache.has_source_frame("src_resume", f) for f in range(1, 11))

    _pump_events(qtbot, all_cached, timeout_ms=3000)
    assert all(cache.has_source_frame("src_resume", f) for f in range(1, 11))
    engine.cancel_pending()


def test_immediate_frame_ready_updates_viewer_during_realtime_playback():
    from openreview.ui.main_window import MainWindow

    calls = []

    class _FakeViewport:
        def __init__(self, displayed_frame: int):
            self.current_frame = displayed_frame

        def set_primary_frame(self, frame, data, logical_size=None, is_proxy=False):
            self.current_frame = frame
            calls.append(frame)

    fake_win = types.SimpleNamespace(
        cache=RingBufferCache(max_memory_mb=16.0, mode=CacheMode.OFF, enable_disk_cache=False),
        clock=types.SimpleNamespace(current_frame=105, is_playing=True, shuttle_speed=1.0),
        viewport=_FakeViewport(displayed_frame=90),
        session_graph=types.SimpleNamespace(
            sources={},
            get_active_viewable=lambda: None,
        ),
        _update_pinned_frame=lambda *a, **kw: None,
        _update_resolution_status=lambda *a, **kw: None,
        _update_hud_scopes=lambda *a, **kw: None,
    )

    frame_data = np.ones((16, 16, 4), dtype=np.float16)

    # Frame 102 finishes late while playhead is at 105 (viewer was stuck at 90) -> must update to 102
    MainWindow._on_immediate_frame_ready(fake_win, 102, 102, "s1", True, frame_data, False)
    assert calls == [102]
    assert fake_win.viewport.current_frame == 102

    # Older frame 100 arrives even later -> must NOT regress viewer below 102
    MainWindow._on_immediate_frame_ready(fake_win, 100, 100, "s1", True, frame_data, False)
    assert calls == [102]

    # When paused, mismatched frame must be ignored
    fake_win.clock.is_playing = False
    MainWindow._on_immediate_frame_ready(fake_win, 104, 104, "s1", True, frame_data, False)
    assert calls == [102]


def test_disk_frame_cache_orvf_async_and_sync_roundtrip(tmp_path):
    from openreview.core.cache import DiskFrameCache
    import time

    dc = DiskFrameCache(cache_dir=str(tmp_path), max_disk_mb=50.0, auto_cleanup=False)
    arr = np.arange(16 * 16 * 4, dtype=np.float16).reshape((16, 16, 4))

    assert dc.put_async("s1", 10, arr)
    # Immediately readable from pending_writes before disk flush
    got_pending = dc.get("s1", 10)
    assert got_pending is not None
    assert np.array_equal(got_pending, arr)

    # Wait for background writer to flush .orvf file
    deadline = time.time() + 3.0
    while time.time() < deadline:
        with dc._lock:
            if ("s1", 10) in dc._disk_files:
                break
        time.sleep(0.02)

    with dc._lock:
        path = dc._disk_files.get(("s1", 10))
    assert path is not None and path.endswith(".orvf")

    got_disk = dc.get("s1", 10)
    assert got_disk is not None
    assert np.array_equal(got_disk, arr)
    dc.cleanup()


def test_distance_aware_eviction_protects_active_playhead_window(tmp_path):
    # 256x256x4 float16 = 0.5 MB/frame -> 2.0 MB budget holds 4 frames
    cache = RingBufferCache(
        max_memory_mb=2.0,
        lookahead_frames=2,
        lookbehind_frames=1,
        mode=CacheMode.PLAY_AHEAD,
        enable_disk_cache=True,
        max_disk_mb=50.0,
        disk_cache_dir=str(tmp_path),
    )
    cache.set_active_source("s1")
    cache.update_playhead(10)

    arr = np.zeros((256, 256, 4), dtype=np.float16)
    # Insert far frame 1, then active window frames 9, 10, 11, 12
    for f in (1, 9, 10, 11, 12):
        cache.put_source_frame("s1", f, arr.copy())

    # Frame 1 (outside [9, 12]) must be evicted to SSD while [9..12] stay in RAM
    assert not cache.has_source_frame_ram("s1", 1)
    assert cache.has_source_frame("s1", 1)
    for f in (9, 10, 11, 12):
        assert cache.has_source_frame_ram("s1", f)


def test_ssd_to_ram_lookahead_promotion_without_redecode(qtbot, tmp_path):
    cache = RingBufferCache(
        max_memory_mb=8.0,
        lookahead_frames=3,
        lookbehind_frames=1,
        mode=CacheMode.PLAY_AHEAD,
        enable_disk_cache=True,
        max_disk_mb=50.0,
        disk_cache_dir=str(tmp_path),
    )
    cache.set_active_source("s_prom")
    arr = np.ones((64, 64, 4), dtype=np.float16) * 0.42
    # Store frame 15 directly on SSD only (not in RAM)
    assert cache.put_source_frame_disk_only("s_prom", 15, arr)
    assert not cache.has_source_frame_ram("s_prom", 15)
    assert cache.has_source_frame("s_prom", 15)

    class _CountingReader(_DummyReader):
        def __init__(self):
            super().__init__()
            self.read_calls = 0

        def read_frame(self, frame: int):
            self.read_calls += 1
            return super().read_frame(frame)

    reader = _CountingReader()
    engine = ReaderEngine(reader=None, cache=cache)
    engine._rust_engine = None

    engine.request_prefetch(1, 20, current_frame=14, resolver_fn=lambda tf: [("s_prom", tf, reader)], max_batch=5)

    def promoted():
        QCoreApplication.processEvents()
        return cache.has_source_frame_ram("s_prom", 15)

    _pump_events(qtbot, promoted, timeout_ms=3000)
    assert cache.has_source_frame_ram("s_prom", 15)
    # Frame 15 was promoted from SSD without re-decoding via reader
    # (other frames in window like 14, 16, 17 may call reader, so verify frame 15 data matches SSD arr)
    got = cache.get_source_frame("s_prom", 15)
    assert np.allclose(got, arr)
    engine.cancel_pending()


def test_request_immediate_frame_decodes_uncached_frame(qtbot):
    cache = RingBufferCache(max_memory_mb=8.0, mode=CacheMode.OFF, enable_disk_cache=False)
    reader = _DummyReader(0.33)
    engine = ReaderEngine(reader=reader, cache=cache)

    results = []
    engine.request_immediate_frame(
        "s_imm",
        42,
        42,
        reader=reader,
        downsample=False,
        callback=lambda tf, sf, sid, ok, data, is_proxy=False: results.append((tf, ok, data is not None)),
    )

    _pump_events(qtbot, lambda: len(results) == 1, timeout_ms=3000)
    assert results == [(42, True, True)]


def test_render_stroke_pen_uses_no_brush_after_text_stroke(qtbot):
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtCore import Qt
    from openreview.widgets.viewport import ViewportCanvas
    from openreview.models.annotations import Stroke, ShapeType

    vp = ViewportCanvas()
    qtbot.addWidget(vp)
    vp._img_width = 100
    vp._img_height = 100

    img = QImage(200, 200, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    try:
        text_stroke = Stroke(shape_type=ShapeType.TEXT, points=[(0.1, 0.1)], color=(255, 255, 255, 255), width=2.0, text="Hi")
        vp._render_stroke(painter, text_stroke)
        # Brush was set to dark background for TEXT
        assert painter.brush().style() != Qt.BrushStyle.NoBrush

        pen_stroke = Stroke(shape_type=ShapeType.PEN, points=[(0.2, 0.2), (0.8, 0.2), (0.8, 0.8)], color=(255, 200, 0, 255), width=3.0)
        vp._render_stroke(painter, pen_stroke)
        # Must reset brush to NoBrush for PEN/shapes so open strokes aren't filled dark
        assert painter.brush().style() == Qt.BrushStyle.NoBrush
    finally:
        painter.end()


def test_unified_ram_budget_accounts_for_rust_ram_and_pending_writes(tmp_path):
    cache = RingBufferCache(
        max_memory_mb=2.0,
        lookahead_frames=1,
        lookbehind_frames=1,
        mode=CacheMode.PLAY_AHEAD,
        enable_disk_cache=True,
        max_disk_mb=50.0,
        disk_cache_dir=str(tmp_path),
    )
    cache.set_active_source("s_unified")

    # Simulate Rust engine using 1.5 MB of RAM out of the 2.0 MB unified budget
    class _FakeRust:
        def __init__(self):
            self.limit = 0

        def get_used_ram_bytes(self):
            return int(1.5 * 1024 * 1024)

        def set_ram_limit_mb(self, mb):
            self.limit = mb

        def get_cached_frames(self, sid):
            return []

        def get_cached_proxy_frames(self, sid):
            return []

        def get_ram_cached_frames(self, sid):
            return []

        def get_disk_cached_frames(self, sid):
            return []

    cache._rust_engine = _FakeRust()
    cache._is_rust_enabled = lambda: True

    # 256x256x4 float16 = 0.5 MB per frame
    arr = np.zeros((256, 256, 4), dtype=np.float16)
    cache.put_source_frame("s_unified", 1, arr.copy())
    cache.put_source_frame("s_unified", 2, arr.copy())

    # Combined Python + Rust + pending must stay bounded near 2.0 MB (never 150%+ overshoot)
    with cache._lock:
        assert cache._used_bytes <= int(0.5 * 1024 * 1024)
    assert cache._rust_engine.limit >= 64


def test_request_uncached_playback_frames_prequeues_lookahead():
    from openreview.ui.main_window import MainWindow

    requested = []
    fake_win = types.SimpleNamespace(
        clock=types.SimpleNamespace(is_playing=True, shuttle_speed=1.0, in_frame=1, out_frame=20),
        cache=types.SimpleNamespace(has_source_frame=lambda sid, f, allow_proxy=False: False),
        reader_engine=types.SimpleNamespace(
            request_immediate_frame=lambda sid, sf, tf, reader=None, downsample=False, callback=None: requested.append((sf, downsample))
        ),
        _on_immediate_frame_ready=lambda *a, **kw: None,
    )

    MainWindow._request_uncached_playback_frames(fake_win, "s1", 10, 10, reader=object(), use_proxy=True)
    # Current frame 10 + 3 lookahead frames (11, 12, 13) all queued with proxy=True
    assert requested == [(10, True), (11, True), (12, True), (13, True)]


def test_viewport_drop_probes_asynchronously_without_blocking_gui(qtbot, tmp_path, monkeypatch):
    import time
    from PySide6.QtCore import QObject, Signal
    from openreview.ui.main_window import MainWindow
    from openreview.models.session_graph import SourceItem

    media_file = tmp_path / "plate.exr"
    media_file.write_bytes(b"dummy")

    toasts = []
    added_batches = []
    created_stacks = []

    class _SignalHolder(QObject):
        _drop_probe_completed = Signal(list, str, list)

    holder = _SignalHolder()

    def slow_probe(p):
        time.sleep(0.15)
        return SourceItem(id="src_drop", name="plate.exr", path=p)

    import openreview.models.session_graph as sg_mod
    monkeypatch.setattr(sg_mod, "build_source_item_from_path", slow_probe)

    fake_win = types.SimpleNamespace(
        _drop_probe_completed=holder._drop_probe_completed,
        viewport=types.SimpleNamespace(show_toast=lambda msg: toasts.append(msg)),
        session_graph=types.SimpleNamespace(
            stacks={},
            get_active_viewable=lambda: None,
            add_sources_batch=lambda items: added_batches.extend(items),
            create_stack=lambda name, source_ids, compare_mode="switch": (
                created_stacks.append((name, source_ids)) or types.SimpleNamespace(name=name, id="stk1")
            ),
        ),
        statusBar=lambda: types.SimpleNamespace(showMessage=lambda *a, **kw: None),
    )
    holder._drop_probe_completed.connect(
        lambda items, tgt, sids: MainWindow._finish_viewport_drop_target(fake_win, items, tgt, sids)
    )

    t0 = time.monotonic()
    MainWindow._on_viewport_files_dropped_target(fake_win, [str(media_file)], "stack")
    elapsed = time.monotonic() - t0

    # Must return immediately (< 50ms) without waiting for the 150ms probe
    assert elapsed < 0.05
    assert toasts and "Loading plate.exr" in toasts[0]

    _pump_events(qtbot, lambda: len(created_stacks) == 1, timeout_ms=3000)
    assert len(added_batches) == 1
    assert created_stacks == [("Default stack", ["src_drop"])]


def test_layout_compositor_outputs_float16_and_skips_f32_roundtrip():
    from openreview.core.layout_compositor import composite_layout_grid
    from openreview.models.session_graph import LayoutView, SourceItem

    s1 = SourceItem(id="s1", name="A", width=160, height=90)
    s2 = SourceItem(id="s2", name="B", width=160, height=90)
    layout = LayoutView(id="lay1", name="Grid", source_ids=["s1", "s2"], scale_pct=50)
    tile = np.full((90, 160, 4), 0.5, dtype=np.float16)

    comp = composite_layout_grid(layout, {"s1": s1, "s2": s2}, lambda _src: tile)
    assert comp.dtype == np.float16
    assert comp.shape[2] == 4


def test_stack_switch_mode_skips_hidden_layer_b_upload(qtbot):
    from openreview.models.session_graph import StackView, SourceItem
    from openreview.widgets.viewport import ViewportCanvas
    from openreview.ui.main_window import MainWindow

    src_a = SourceItem(id="sa", name="A", width=64, height=64)
    src_b = SourceItem(id="sb", name="B", width=64, height=64)
    stk = StackView(id="stk1", name="Stack", source_ids=["sa", "sb"], compare_mode="switch")
    stk.index_a = 0
    stk.index_b = 1
    stk.current_layer_index = 0

    cache = RingBufferCache(max_memory_mb=16.0, mode=CacheMode.ALL, enable_disk_cache=False)
    cache.put_source_frame("sa", 10, np.ones((64, 64, 4), dtype=np.float16))
    cache.put_source_frame("sb", 10, np.zeros((64, 64, 4), dtype=np.float16))

    vp = ViewportCanvas()
    qtbot.addWidget(vp)
    ref_calls = []
    orig_set_ref = vp.set_reference_frame
    vp.set_reference_frame = lambda data, logical_size=None, repaint=True: (
        ref_calls.append(data is not None),
        orig_set_ref(data, logical_size=logical_size, repaint=repaint),
    )

    fake_win = types.SimpleNamespace(
        cache=cache,
        clock=types.SimpleNamespace(is_playing=True, shuttle_speed=1.0, current_frame=10),
        viewport=vp,
        session_graph=types.SimpleNamespace(
            sources={"sa": src_a, "sb": src_b},
            get_active_viewable=lambda: stk,
        ),
        sync_engine=types.SimpleNamespace(is_connected=False),
        _is_scrubbing=False,
        _async_drop_active=False,
        _sync_viewport_pixel_aspect=lambda *a, **kw: None,
        _update_pinned_frame=lambda *a, **kw: None,
        _update_resolution_status=lambda *a, **kw: None,
        _update_hud_scopes=lambda *a, **kw: None,
        _sync_matte_frame=lambda *a, **kw: None,
        _trigger_prefetch=lambda: None,
        _can_broadcast_presenter=lambda: False,
    )

    MainWindow._on_frame_changed(fake_win, 10)
    # In 'switch' mode showing Layer A, Layer B must NOT be fetched or uploaded
    assert True not in ref_calls
    assert vp._image_a is not None
    assert vp._image_b is None
