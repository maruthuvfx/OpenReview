# Changelog

All notable changes to **OpenReview** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [2.3.1] - 2026-12-18

### Changed
- **Float16 Layout Compositor Fast-Path (`layout_compositor.py`)**: `composite_layout_grid()` now initializes and outputs native `float16` RGBA arrays matching `RGBA16F` GPU uploads and skips `float32` round-trip conversions when input tiles are already `float16` RGBA.
- **Stack `'switch'` Mode GPU Upload Optimization (`main_window.py`, `viewport.py`)**: In `StackView` `'switch'` mode, OpenReview now skips fetching and uploading the hidden Layer B texture when Layer A is displayed, and supports `repaint: bool = True` on `set_reference_frame()` to eliminate redundant viewport repaints.

---

## [2.3.0] - 2026-12-18

### Added
- **EXR `displayWindow` Clipping & Overscan BBox Warning (`image_io.py`, `metadata.py`, `viewport.py`)**: Added `conform_exr_to_display_window()` and `has_exr_bbox_overflow()` to automatically clip overscan `dataWindow` bounds to `displayWindow`, pad underscan regions cleanly, and surface a persistent on-viewport warning badge (`set_bbox_warning`) when EXR bounding boxes exceed format bounds.
- **Continuous RAM + SSD Preloading & Non-Cached Region Playback (`cache.py`, `reader.py`, `session_graph.py`)**: Enhanced `PLAY_AHEAD` to continuously preload full active scopes into RAM and `.orvf` SSD disk cache, preload all layers in multi-source stacks/layouts, promote SSD frames back to RAM without re-decoding, and update the viewer reliably during uncached realtime timeline region playback.
- **Distance-Aware Cache Eviction & Unified RAM Accounting**: Added distance-aware eviction protecting the active playhead window and unified RAM budget accounting across Rust RAM and pending disk writes.
- **Strict Remote Dailies Sync (`sync_engine.py`, `main_window.py`)**: Added `FULL_STATE` late-joiner synchronization, `FRAME_STROKES` per-frame annotation sync, presenter-to-follower playback/scrub/color/media mirroring, and strict follower transport lock.
- **`T` Text Annotation Shortcut & `Ctrl+Drag` Viewport Scrubbing (`shortcuts.py`, `markup_tools.py`, `viewport.py`)**: Registered `T` (`annot.toggle_text`) to toggle the Text annotation tool directly without forcing palette visibility; updated viewport scrubbing to require `Ctrl+Click+Drag` so plain single-clicks toggle play/pause cleanly.
- **Refreshed Overview Portal & Screenshots (`docs/html/index.html`, `README.md`)**: Updated overview pages to `v2.3.0` with EXR BBox warning, Remote Dailies Sync, and refreshed workspace screenshots.

### Fixed
- **Annotation Pen Brush Leakage**: Fixed pen stroke rendering accidentally retaining a fill brush after rendering a text stroke.
- **Proxy Aspect & Pixel Aspect Ratio Persistence**: Preserved established native aspect ratios when proxies omit `logical_size`, and persisted per-source manual pixel aspect ratio overrides.
- **Non-Blocking Drag-and-Drop Probing**: Viewport media drops now probe asynchronously without stalling the GUI thread.

---

## [2.2.0] - 2026-12-09

### Added
- **3-Tier Rust+Python Caching & 8K Proxy Engine (`cache.rs`, `scheduler.rs`, `cache.py`)**: Added bounded Tier-1 RAM + Tier-2 LZ4 NVMe Disk spillover (`set_disk_limit_mb`, `set_disk_cache_dir`, `get_ram_cached_frames`, `get_disk_cached_frames`) and scale-tagged proxy caching (`scale=2/4`) capable of sustaining 1,000+ frame 8K sequences cleanly within strict RAM budgets.
- **Uniform Proxy Conversion & Auto-Proxy Recommendation**: Added `set_source_proxy_scale` and `should_use_auto_proxy` to seamlessly convert sources to uniform 1/2 or 1/4 proxy modes while purging mismatched full-res frames.
- **Locked Proxy Aspect Ratio & Stack Fitting (`viewport.py`, `shader_builder.py`)**: Stored independent logical dimensions (`logical_size`, `_ref_logical_size`) on primary and reference layers so 1/2 and 1/4 proxies (including odd integer-divided CinemaScope heights) never stretch or alter viewport aspect ratio, and Layer B fits cleanly inside Layer A with aspect-preserving letterbox/pillarbox.
- **Audio-Mastered Playback Clock & Streaming PCM Backend (`audio_engine.py`, `clock.py`, `timeline.py`)**: Added streaming PCM WAV audio backend with `PlaybackClock` audio-mastered synchronization, immediate pause stop, deleted `QIODevice` micro-scrubber recovery, and Play Every Frame / Realtime timing toggle pill on the timeline.
- **GitHub Auto-Updater & Platform Asset Resolution (`updater.py`)**: Updated `SoftwareUpdater` to query `maruthuvfx/OpenReview` releases, automatically select OS-matching installers (`.msi`/`.zip` on Windows, `.deb` on Linux), download & stage updates, and notify users in `MainWindow` with opt-out preference support.
- **Refreshed Overview Portal & Screenshots (`docs/html/index.html`, `README.md`)**: Updated interactive documentation portal and README with v2.2.0 architecture, fresh UI screenshots, and v2.0–v2.2 highlights.

### Fixed
- **Cache Proxy Flag Accuracy**: Prevented mixed full-res/proxy state in `RingBufferCache.is_source_frame_proxy()` when switching proxy scales.
- **Audio Scrubber Stability**: Fixed crash/silence when `QIODevice` is deleted during rapid scrub/seek transitions.

---

## [2.1.0] - 2026-11-16

### Added
- **Multi-Track Timeline Mode (`multitrack_timeline.py`, `timeline_sequence.py`)**: Full non-linear editorial timeline workspace activated via `F10`. Supports unlimited video and audio tracks, track headers with mute/solo/lock, interactive clip dragging, playhead ruler, and sub-frame audio synchronization.
- **Editorial Conform & Media Relinking Wizard (`conform_dialog.py`, `core/conform/`)**: Studio conform engine parsing CMX 3600 EDL, Final Cut Pro XML, and AAF files with timecode matching, recursive directory search, and intelligent media relinking.
- **OpenTimelineIO (.otio) Integration (`timeline_exporter.py`)**: Seamless import and export of industry-standard `.otio` sequences preserving multi-track arrangements, clip names, and In/Out timecodes.
- **Stackable GPU Soft Effects (`soft_effects_inspector.py`)**: Non-destructive real-time effect cards applied directly to timeline clips, including CDL Grade (`slope`, `offset`, `power`, `saturation`), Transform/Reformat, Retime, Crop & Blanking Masks, and Burn-in Text.
- **Editorial Cut List Spreadsheet (`spreadsheet_widget.py`)**: High-density shot spreadsheet with two-way selection sync, shot status management (`MATCHED`, `WIP`, `APPROVED`, `CONFLICT`, `HOLD`), reel tags, and custom metadata inspection.
- **Broadcast SDI & Secondary Display Monitor (`sdi_monitor.py`)**: Direct hardware broadcast monitor-out supporting Blackmagic DeckLink devices and secondary monitor full-screen mirror with zero tear and dedicated color profile routing.
- **Dynamic Export Template Token Builder (`export_template_builder.py`)**: Visual breadcrumb pattern builder with token chips (`{project}`, `{shot}`, `{version}`, `{date}`, `{track}`, `{resolution}`, `{ext}`) for automated studio delivery directories and file naming.
- **Sequence & Project Settings Dialog (`sequence_settings_dialog.py`)**: Dedicated sequence settings modal for configuring canvas resolution presets (HD, 2K, 4K, Scope, Vertical 9:16), FPS, starting timecode (e.g. `00:00:00:00`), and working color space.
- **Audio Waveform Cache (`waveform_cache.py`)**: Fast persistent background calculation and rendering of visual audio waveforms with sub-millisecond audio scrub sync.
- **Editorial Trimming Tools**: Interactive head/tail ripple trimming (`Q` / `W`), split razor cut (`C`), gap ripple delete, and linked video/audio clip manipulation.
- **Dynamic Viewport Sliders Scaling**: Viewport on-screen color slider overlay expanded to 90% viewport width with piecewise linear mapping ensuring exactly 1.0 at the centered 50% midpoint.

### Changed
- **Aspect Ratio Consistency**: Preserved strict pixel aspect ratios across Stacking, Sequence, and Layout modes without jumping or stretching during media switching.
- **Cache Persistence**: In-memory ring buffer now reliably retains cached frames across media switching and region bounds modifications, evicting only upon explicit clear or session close.
- **DCC & Python Timeline API (`sdk/timeline_api.py`)**: Expanded programmatic SDK for remote shot conforming, clip insertion, and external automation via IPC.

### Fixed
- **Canvas Scrubbing Bounds**: Eliminated timeline playhead wrapping and clamped boundary transport cleanly at start and end frames.
- **Audio Mute Sync**: Fixed mute button state and icon desynchronization during rapid transport toggling.
- **Dock Gap Elimination**: Removed unwanted layout borders and dock margins in timeline editorial workspaces.

---

## [2.0.0] - 2026-11-04

### Architecture Milestone: Native Rust Engine
- **Native Rust Acceleration Engine (`crates/openreview-engine`)**: Major architecture transition incorporating compiled Rust extensions (`openreview_engine`) with PyO3, Rayon parallel work-stealing decoders, memory-mapped I/O (`memmap2`), and LZ4 NVMe cache streaming.
- **50% RAM Savings**: Native half-float (`f16`) RGBA frame buffers in memory reducing memory consumption from 31.6 MB/frame down to 15.8 MB/frame on 1080p HDR plates.

### Performance Benchmark Results (v2.0.0 Rust vs v1.3.0 Python)
| Performance Metric | v1.3.0 (Python Baseline) | v2.0.0 (Native Rust Engine) | Speedup / Improvement |
| :--- | :--- | :--- | :--- |
| **Multi-Channel Contact Sheet (8 passes)** | 63.05 ms / sheet | **12.14 ms / sheet** | **5.2x Faster** (Direct Rayon single-pass parse) |
| **VFX Sequence Discovery (1,200 frames)** | 6.18 ms | **1.91 ms** | **3.2x Faster** (Native parallel directory scanner) |
| **Frame Buffer Allocation Overhead** | 27.00 us / frame | **3.96 us / frame** | **7.0x Faster** (92.6% pool hit ratio, Zero GC) |
| **Async Scopes GUI Dispatch Stall** | 247.37 ms (GUI Frozen) | **0.11 ms** | **2,138x Latency Reduction** (Drop-free 60 FPS) |
| **Video Reverse Scrubbing (GOP Cache)** | 39.73 ms / frame | **0.11 ms / frame** | **355.9x Faster** (Instant in-memory GOP seek) |
| **GPU Texture Upload Dispatch (PBO DMA)** | 66.25 ms / frame | **3.09 us / frame** | **21,441x Latency Reduction** (Decoupled DMA) |
| **HDR Frame Memory Footprint (1080p)** | 31.6 MB / frame (f32) | **15.8 MB / frame (f16)** | **50% Memory Savings** |

### Added
- **Multi-Channel EXR Matrix & Routing (`hud_channel_matrix.py`, `exr_matrix.py`)**: Interactive matrix grid for routing arbitrary EXR channels (Color, Diffuse, Specular, Normals, Depth, Cryptomatte) to RGBA viewports with quick soloing presets.
- **Batch Media Export Queue & Deliverables Manager (`batch_export_dialog.py`, `batch_export.py`)**: Dedicated batch export manager supporting multi-job queues, Apple ProRes (422/4444), H.264, H.265, and image sequence deliverables with hardware acceleration autodetection (NVENC, QSV, AMF, VideoToolbox).
- **Studio Workspaces Manager (`workspaces.py`)**: Built-in production layout presets including "Review & Dailies", "Color & QC", "Comp Analysis", and "Multi-Channel EXR", with persistent custom workspace creation and hotkey switching.
- **Interactive Color Sliders Overlay (`color_sliders_overlay.py`)**: Dynamic viewport overlay with precision ruler sliders for Gain, Gamma, Saturation, and Hue, supporting live two-way synchronization with the top control bar.
- **Hierarchical Metadata Tree Inspector (`metadata_tree_widget.py`, `metadata_tree.py`)**: Unified multi-domain attribute inspector organizing production metadata into Pinned Key Attributes, OpenEXR Headers, ExifTool camera tags, Video Codecs, and OCIO transforms with instant text filtering.
- **Asynchronous Off-Thread Scopes Engine (`hud_scopes_async.py`)**: Decoupled background calculation for Waveform, Vectorscope, and Histogram monitors, completely eliminating main GUI thread stalls during 4K/8K playback.
- **Audio Micro-Scrubber with De-Clicking (`micro_scrubber.py`)**: Sub-frame accurate audio transport engine featuring cosine attack/decay envelopes to eliminate playback audio pop/click artifacts during scrub.
- **Zero-Copy Frame Buffer Pool (`buffer_pool.py`)**: High-throughput memory pool recycling large image array buffers across decode and playback cycles.
- **OCIO 3D LUT Baker (`ocio_baker.py`)**: High-speed LUT baking engine with analytical ACES support, multi-view prewarming, and LRU cache eviction.

---

## [1.3.0] - 2026-11-01

### Added
- **Live Real-Time Waveform Monitor (`hud_waveform.py`)**: Added dedicated Waveform HUD supporting RGB Overlay, RGB Parade, and Luma (Y) trace modes with phosphor intensity glow and broadcast graticule scale.
- **Live Real-Time Vectorscope Monitor (`hud_vectorscope.py`)**: Added dedicated Vectorscope HUD displaying chrominance (Cb, Cr) signals, Rec.709 75%/100% color targets, I-axis / skin-tone line, and trace accumulation.
- **Generic Standard Colorspaces Catalog (`standard_colorspaces.py`)**: Integrated Foundry Nuke-aligned transfer functions and curves for linear, sRGB, rec709, Cineon, Gamma 1.8, Gamma 2.2, Panalog, REDLog, ViperLog, REDSpace, and Raw.
- **Intelligent Auto Colorspace Detection**: Automatic identification of color spaces from file metadata, camera header tags (RED, ARRI, Sony S-Log), and container attributes with fallback heuristics.
- **Per-Clip Colorspace Assignment & Persistence**: Dropdown selector in Sources panel to override input color space per media item, persisted seamlessly across sessions.
- **Adaptive Playback & Scrubbing Engine**: Dynamic proxy downsampling (`InteractiveDecodeTask`) for butter-smooth, drop-free playback and scrubbing across 4K/8K media, instantly upgrading to pristine full-resolution upon pausing or resting.
- **Asynchronous Dual-Queue & Cooperative Cancellation**: Non-blocking reader engine with `CancellationToken` preventing queue backpressure during rapid JKL bidirectional transport.
- **Dedicated Frame Rate Dialog (`frame_rate_dialog.py`)**: Sleek keyboard-first floating modal for selecting playback FPS with standard VFX preset pills (23.976, 24, 25, 29.97, 30, 48, 50, 59.94, 60), direct numerical entry, and `Ctrl+Alt+R` hotkey.
- **Per-Media Premultiplied Alpha Control**: Per-clip premultiplication toggle with auto-detection for transparent PNG/EXR graphics.
- **Per-Media Annotation Stashing**: Vector drawings and notes are automatically stashed and restored per source clip across session switches.
- **Optimized PNG-8 Palette Export**: High-performance PNG export pipeline with PNG-8 quantized palette mode, configurable Floyd-Steinberg dithering, and multithreaded compression.
- **Automatic Downscaling (> Full HD)**: Delivery preference and export dialog option to automatically downscale 4K/8K images to Full HD (1920x1080) for rapid client previews and review sheets.
- **New Shortcuts & Navigation**: Added Export Annotations (`Ctrl+Shift+E`), Fit Width (`W` / `Shift+W` / `Alt+W`), and protected viewer zoom-scroll against accidental trackpad triggers.

### Changed
- **Default Image Export Format**: Set JPEG (85% quality) as the default format for single frame and image sequence exports with automatic Full HD downscaling support.
- **Session Window Title**: Enhanced window title bar with clean asterisk (`*`) indicators for unsaved changes and clear file paths.
- **Preferences Dialog**: Added new "Export & Delivery" configuration tab exposing default formats, PNG quantization parameters, and PDF report styling.

### Fixed
- **Scrubbing Bottlenecks**: Eliminated UI hangs during rapid scrub by canceling stale in-flight decode tasks before queuing new ones.
- **Viewer Trackpad Zoom Sensitivity**: Protected against inadvertent zoom spikes from high-precision trackpads and mouse wheel bounce.
- **Menu Hierarchy**: Streamlined Help and Window menus, removing duplicate action registrations.

---

## [1.2.0] - 2026-10-25

### Added
- **Draggable Scroll Area**: Added `DraggableScrollArea` widget allowing smooth middle-mouse and touch-drag canvas panning across multi-source panels and inspectors.
- **Floating HUD Opacity & Dynamic Resizing**: Interactive opacity control slider and 8-directional edge/corner resize handles for all 12 floating workstation HUDs.
- **System Utilities Module**: Added `system_utils.py` with cross-platform physical RAM detection, GPU driver inspection, and OS file manager reveal helpers.
- **Deep Source Media Metadata**: Full extraction of EXR channel topologies, video container streams, audio sampling rates, pixel aspect ratios, and color space tags.
- **Viewer Drag Overlay**: Visual drag-and-drop overlay indicator on the OpenGL viewport providing instant feedback during clip ingestion.
- **PDF Export Preferences & Layout**: Configurable page orientation, margin presets, DPI scaling, and multi-frame contact sheet report layouts.
- **Dynamic Stack Source Details**: Live metadata and resolution readouts dynamically linked to the active layer within composite stacks.

### Fixed
- **Cache Eviction**: Resolved ring buffer cache lockups during rapid JKL bidirectional scrubbing over high-bitrate video clips.
- **Timeline Transport Bounds**: Corrected frame clamp math when moving between sequences with disparate frame numbering (e.g. 1001-1150 vs 1-240).
- **Comp QC Softclip Knee**: Fixed highlight compression curve math in the `xtra-qc-Utils` diagnostic shader.
- **Annotation Frame-Matching**: Fixed stroke undo/redo history retention when scrubbing across non-annotated intermediate frames.
- **Sequence Parser**: Improved single-frame VFX plate detection and non-sequential frame range parsing.

---

## [1.1.0] - 2026-10-18

### Added
- **Built-in Comp QC Package (`xtra-qc-Utils`)**: Complete compositing quality control toolset with non-destructive diagnostic color adjustments, softclip knee highlight compression, and specialized inspection filters (Grain Check, High-Pass, Black Levels, NaN/Inf hunting, HSL soloing).
- **About & License Dialog**: Full interactive credits dialog with system specifications and searchable third-party open-source license browser (`licenses.py`).
- **Modernized Dock Title Bars**: Custom dark-themed dock headers with dedicated minimize, undock/float, and close controls.
- **Dynamic Two-Tier Caching**: High-speed RAM ring buffer coupled with persistent multi-gigabyte `DiskCache` prefetching.
- **Studio Feature Manual**: Exhaustive 12-domain technical documentation guide (`docs/features.md`).

---

## [1.0.1] - 2026-10-15

### Added
- **Multi-Part OpenEXR Contact Sheet**: Grid inspection and soloing of all sub-parts, multi-layer AOVs, and display windows.
- **Deep EXR Metadata Inspector**: Detailed header inspection, channel mappings, compression algorithms, and chromaticities.
- **Async Source Loader Engine**: Multi-threaded non-blocking loader with cancellation tokens for ultra-high-bitrate clips.
- **Persistent In/Out Auto-Snap & Range Memory**: Per-view In/Out mark retention and auto-fitting across session switches.
- **High-DPI Vector Icons & Branding**: Complete multi-resolution Windows ICO (16px to 256px), horizontal header logo, and scalable SVG suite.

---

## [1.0.0] - 2026-10-14

### Added
- **Initial Production Release**: Studio-grade VFX sequence playback, HDR color inspection, compositing comparison, and dailies review desktop workstation.
- **Hardware-Accelerated Viewport**: OpenGL 3.3+ Core Profile with double-buffered asynchronous PBO DMA texture streaming and native `RGBA16F`/`RGBA32F` float textures.
- **9-Stage GLSL Color Pipeline**: Seamless OpenColorIO v2 integration (ACES 1.3 / 2.0, Cineon, LogC, Rec.709, sRGB), Exposure, Gain, Gamma, ASC CDL, 3D LUTs, Invert, and Out-of-Range zebra warnings.
- **A/B Split Wipes & Difference QC**: Multi-angle split wipe controller with difference boost and plate-to-comp alignment tools.
- **Resolution-Independent Vector Markups**: Freehand pen, shapes, callouts, and frame annotations with export to CSV/JSON/burn-in video.
- **Sub-Frame Audio Engine & Dailies Sync**: Scrubbing audio bursts, drift resync, and multi-user TCP remote playback sync.
- **Distribution Packages**: 64-bit Windows Installer (.msi), Windows Portable (.zip), Linux Debian (.deb), and Linux RedHat (.rpm).
