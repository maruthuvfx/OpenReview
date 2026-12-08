use std::collections::HashMap;
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Instant;
use crossbeam_channel::{bounded, Sender, Receiver};
use parking_lot::RwLock;
use lz4_flex::{compress_prepend_size, decompress_size_prepended};
use crate::buffer::NativeFrame;

#[derive(Clone)]
struct CachedMetadata {
    width: u32,
    height: u32,
    channels: u32,
    is_f16: bool,
}

#[derive(Clone)]
struct DiskEntry {
    path: PathBuf,
    meta: CachedMetadata,
    byte_len: usize,
    last_access: Instant,
}

struct SpillTask {
    key: (String, String, i32),
    frame: Arc<NativeFrame>,
    disk_dir: PathBuf,
}

pub struct TieredCache {
    ram_limit_bytes: AtomicUsize,
    used_ram_bytes: AtomicUsize,
    disk_limit_bytes: AtomicUsize,
    used_disk_bytes: AtomicUsize,
    ram_entries: RwLock<HashMap<(String, String, i32), (Arc<NativeFrame>, Instant)>>,
    proxy_entries: RwLock<HashMap<(String, String, i32), (Arc<NativeFrame>, u32, Instant)>>,
    disk_entries: RwLock<HashMap<(String, String, i32), DiskEntry>>,
    source_proxy_scales: RwLock<HashMap<String, u32>>,
    disk_dir: RwLock<PathBuf>,
    spill_sender: Sender<SpillTask>,
}

impl TieredCache {
    pub fn new(ram_limit_mb: usize, disk_cache_dir: Option<PathBuf>) -> Arc<Self> {
        let default_dir = std::env::temp_dir().join(format!("openreview_rust_cache_{}", std::process::id()));
        let dir = disk_cache_dir.unwrap_or(default_dir);
        let _ = fs::create_dir_all(&dir);

        // Bounded spill channel prevents unbounded memory growth if disk is slower than decode
        let (spill_sender, spill_receiver): (Sender<SpillTask>, Receiver<SpillTask>) = bounded(64);

        let cache = Arc::new(Self {
            ram_limit_bytes: AtomicUsize::new(ram_limit_mb.max(128) * 1024 * 1024),
            used_ram_bytes: AtomicUsize::new(0),
            disk_limit_bytes: AtomicUsize::new(20 * 1024 * 1024 * 1024), // 20 GB default
            used_disk_bytes: AtomicUsize::new(0),
            ram_entries: RwLock::new(HashMap::new()),
            proxy_entries: RwLock::new(HashMap::new()),
            disk_entries: RwLock::new(HashMap::new()),
            source_proxy_scales: RwLock::new(HashMap::new()),
            disk_dir: RwLock::new(dir),
            spill_sender,
        });

        let cache_weak = Arc::downgrade(&cache);
        std::thread::Builder::new()
            .name("openreview_disk_spill".into())
            .spawn(move || {
                while let Ok(task) = spill_receiver.recv() {
                    let Some(c) = cache_weak.upgrade() else {
                        break;
                    };
                    c.write_spill_task(task);
                }
            })
            .expect("Failed to spawn disk spill thread");

        cache
    }

    fn write_spill_task(&self, task: SpillTask) {
        // Skip if already on disk
        {
            let disk = self.disk_entries.read();
            if disk.contains_key(&task.key) {
                return;
            }
        }

        let safe_sid = task.key.0.replace(|c: char| !c.is_alphanumeric(), "_");
        let safe_lyr = task.key.1.replace(|c: char| !c.is_alphanumeric(), "_");
        let disk_path = task.disk_dir.join(format!("{}_{}_{}.lz4", safe_sid, safe_lyr, task.key.2));

        let compressed = compress_prepend_size(&task.frame.data);
        let comp_len = compressed.len();

        if let Ok(mut f) = OpenOptions::new().write(true).create(true).truncate(true).open(&disk_path) {
            if f.write_all(&compressed).is_ok() {
                let meta = CachedMetadata {
                    width: task.frame.width,
                    height: task.frame.height,
                    channels: task.frame.channels,
                    is_f16: task.frame.is_f16,
                };
                let mut disk = self.disk_entries.write();
                if let Some(old) = disk.insert(
                    task.key,
                    DiskEntry {
                        path: disk_path,
                        meta,
                        byte_len: comp_len,
                        last_access: Instant::now(),
                    },
                ) {
                    self.used_disk_bytes.fetch_sub(old.byte_len, Ordering::Relaxed);
                }
                self.used_disk_bytes.fetch_add(comp_len, Ordering::Relaxed);
                drop(disk);
                self.evict_disk_if_needed();
            }
        }
    }

    fn evict_disk_if_needed(&self) {
        let max_disk = self.disk_limit_bytes.load(Ordering::Relaxed);
        let mut cur_disk = self.used_disk_bytes.load(Ordering::Relaxed);
        if cur_disk <= max_disk {
            return;
        }

        let mut disk = self.disk_entries.write();
        let mut entries: Vec<((String, String, i32), Instant, usize)> = disk
            .iter()
            .map(|(k, v)| (k.clone(), v.last_access, v.byte_len))
            .collect();
        entries.sort_by_key(|item| item.1);

        for (k, _, byte_len) in entries {
            if cur_disk <= max_disk {
                break;
            }
            if let Some(removed) = disk.remove(&k) {
                let _ = fs::remove_file(&removed.path);
                cur_disk = self.used_disk_bytes.fetch_sub(byte_len, Ordering::Relaxed).saturating_sub(byte_len);
            }
        }
    }

    pub fn set_ram_limit_mb(&self, mb: usize) {
        self.ram_limit_bytes.store(mb.max(64) * 1024 * 1024, Ordering::Relaxed);
        self.evict_if_needed(None);
    }

    pub fn set_disk_limit_mb(&self, mb: usize) {
        self.disk_limit_bytes.store(mb.max(64) * 1024 * 1024, Ordering::Relaxed);
        self.evict_disk_if_needed();
    }

    pub fn set_disk_cache_dir(&self, path: PathBuf) {
        let _ = fs::create_dir_all(&path);
        *self.disk_dir.write() = path;
    }

    pub fn get_used_ram_bytes(&self) -> usize {
        self.used_ram_bytes.load(Ordering::Relaxed)
    }

    pub fn get_ram_limit_bytes(&self) -> usize {
        self.ram_limit_bytes.load(Ordering::Relaxed)
    }

    pub fn get_used_disk_bytes(&self) -> usize {
        self.used_disk_bytes.load(Ordering::Relaxed)
    }

    pub fn get_disk_limit_bytes(&self) -> usize {
        self.disk_limit_bytes.load(Ordering::Relaxed)
    }

    pub fn set_source_proxy_scale(&self, source_id: &str, scale: u32) {
        {
            let mut scales = self.source_proxy_scales.write();
            if scale <= 1 {
                scales.remove(source_id);
            } else {
                scales.insert(source_id.to_string(), scale);
            }
        }

        if scale >= 2 {
            // Uniform proxy mode: purge full-res RAM frames and mismatched-scale proxies for this source
            {
                let mut ram = self.ram_entries.write();
                let keys: Vec<_> = ram.keys().filter(|k| k.0 == source_id).cloned().collect();
                for k in keys {
                    if let Some((f, _)) = ram.remove(&k) {
                        self.used_ram_bytes.fetch_sub(f.data.len(), Ordering::Relaxed);
                    }
                }
            }
            {
                let mut proxy = self.proxy_entries.write();
                let keys: Vec<_> = proxy
                    .iter()
                    .filter(|(k, v)| k.0 == source_id && v.1 != scale)
                    .map(|(k, _)| k.clone())
                    .collect();
                for k in keys {
                    if let Some((f, _, _)) = proxy.remove(&k) {
                        self.used_ram_bytes.fetch_sub(f.data.len(), Ordering::Relaxed);
                    }
                }
            }
        } else {
            // Full-res mode: clear proxy entries for this source
            let mut proxy = self.proxy_entries.write();
            let keys: Vec<_> = proxy.keys().filter(|k| k.0 == source_id).cloned().collect();
            for k in keys {
                if let Some((f, _, _)) = proxy.remove(&k) {
                    self.used_ram_bytes.fetch_sub(f.data.len(), Ordering::Relaxed);
                }
            }
        }
    }

    pub fn get_source_proxy_scale(&self, source_id: &str) -> u32 {
        self.source_proxy_scales.read().get(source_id).copied().unwrap_or(1)
    }

    pub fn promote_from_disk(&self, source_id: &str, layer: &str, frame: i32) -> Option<Arc<NativeFrame>> {
        let key = (source_id.to_string(), layer.to_string(), frame);
        let disk_hit = {
            let mut disk = self.disk_entries.write();
            if let Some(entry) = disk.get_mut(&key) {
                entry.last_access = Instant::now();
                Some((entry.path.clone(), entry.meta.clone()))
            } else {
                None
            }
        };

        if let Some((path, meta)) = disk_hit {
            if let Ok(mut file) = File::open(&path) {
                let mut compressed = Vec::new();
                if file.read_to_end(&mut compressed).is_ok() {
                    if let Ok(decompressed) = decompress_size_prepended(&compressed) {
                        let native_frame = Arc::new(NativeFrame {
                            width: meta.width,
                            height: meta.height,
                            channels: meta.channels,
                            is_f16: meta.is_f16,
                            data: Arc::new(decompressed),
                        });
                        self.put_ram(source_id, layer, frame, Arc::clone(&native_frame));
                        return Some(native_frame);
                    }
                }
            }
        }
        None
    }

    pub fn get_frame(&self, source_id: &str, layer: &str, frame: i32) -> Option<Arc<NativeFrame>> {
        let key = (source_id.to_string(), layer.to_string(), frame);

        // 1. Check RAM cache first
        {
            let mut ram = self.ram_entries.write();
            if let Some(entry) = ram.get_mut(&key) {
                entry.1 = Instant::now();
                return Some(Arc::clone(&entry.0));
            }
        }

        // 2. Check Disk Cache and promote to RAM
        self.promote_from_disk(source_id, layer, frame)
    }

    /// Check if frame is currently in Tier-1 RAM (without disk I/O).
    pub fn has_ram_frame(&self, source_id: &str, layer: &str, frame: i32) -> bool {
        let key = (source_id.to_string(), layer.to_string(), frame);
        self.ram_entries.read().contains_key(&key)
    }

    /// Check if frame is currently in Tier-2 Disk cache.
    pub fn has_disk_frame(&self, source_id: &str, layer: &str, frame: i32) -> bool {
        let key = (source_id.to_string(), layer.to_string(), frame);
        self.disk_entries.read().contains_key(&key)
    }

    /// Retrieve a fast downsampled proxy frame (1/2 or 1/4 resolution).
    pub fn get_proxy_frame(&self, source_id: &str, layer: &str, frame: i32) -> Option<Arc<NativeFrame>> {
        let key = (source_id.to_string(), layer.to_string(), frame);
        let mut proxy_map = self.proxy_entries.write();
        if let Some(entry) = proxy_map.get_mut(&key) {
            entry.2 = Instant::now();
            return Some(Arc::clone(&entry.0));
        }
        None
    }

    /// Store a downsampled proxy frame into the bounded proxy cache.
    pub fn put_proxy_frame(&self, source_id: &str, layer: &str, frame: i32, scale: u32, frame_data: Arc<NativeFrame>) {
        let key = (source_id.to_string(), layer.to_string(), frame);
        let frame_bytes = frame_data.data.len();

        {
            let mut proxy_map = self.proxy_entries.write();
            if let Some(old) = proxy_map.insert(key, (Arc::clone(&frame_data), scale, Instant::now())) {
                let old_len = old.0.data.len();
                if frame_bytes >= old_len {
                    self.used_ram_bytes.fetch_add(frame_bytes - old_len, Ordering::Relaxed);
                } else {
                    self.used_ram_bytes.fetch_sub(old_len - frame_bytes, Ordering::Relaxed);
                }
            } else {
                self.used_ram_bytes.fetch_add(frame_bytes, Ordering::Relaxed);
            }
        }

        self.evict_if_needed(Some(frame));
    }

    pub fn put_frame(&self, source_id: &str, layer: &str, frame: i32, frame_data: Arc<NativeFrame>) {
        self.put_ram(source_id, layer, frame, frame_data);
    }

    fn put_ram(&self, source_id: &str, layer: &str, frame: i32, frame_data: Arc<NativeFrame>) {
        let key = (source_id.to_string(), layer.to_string(), frame);
        let frame_bytes = frame_data.data.len();

        {
            let mut ram = self.ram_entries.write();
            if let Some(old) = ram.insert(key, (Arc::clone(&frame_data), Instant::now())) {
                let old_len = old.0.data.len();
                if frame_bytes >= old_len {
                    self.used_ram_bytes.fetch_add(frame_bytes - old_len, Ordering::Relaxed);
                } else {
                    self.used_ram_bytes.fetch_sub(old_len - frame_bytes, Ordering::Relaxed);
                }
            } else {
                self.used_ram_bytes.fetch_add(frame_bytes, Ordering::Relaxed);
            }
        }

        self.evict_if_needed(Some(frame));
    }

    pub fn evict_if_needed(&self, current_playhead: Option<i32>) {
        let max_bytes = self.ram_limit_bytes.load(Ordering::Relaxed);
        let mut cur_bytes = self.used_ram_bytes.load(Ordering::Relaxed);

        if cur_bytes <= max_bytes {
            return;
        }

        // Collect eviction candidates from both full-res and proxy RAM entries
        #[derive(Clone, Copy, PartialEq, Eq)]
        enum Kind { Full, Proxy }

        let mut candidates: Vec<(Kind, (String, String, i32), usize, i32, Instant)> = Vec::new();
        {
            let ram = self.ram_entries.read();
            for (k, v) in ram.iter() {
                candidates.push((Kind::Full, k.clone(), v.0.data.len(), k.2, v.1));
            }
        }
        {
            let proxy = self.proxy_entries.read();
            for (k, v) in proxy.iter() {
                candidates.push((Kind::Proxy, k.clone(), v.0.data.len(), k.2, v.2));
            }
        }

        if let Some(playhead) = current_playhead {
            // Evict frames furthest from playhead first (never evict exact playhead unless forced)
            candidates.sort_by_key(|item| (std::cmp::Reverse((item.3 - playhead).abs()), item.4));
        } else {
            candidates.sort_by_key(|item| item.4);
        }

        let dir = self.disk_dir.read().clone();

        for (kind, k, byte_len, frm, _) in candidates {
            if cur_bytes <= max_bytes {
                break;
            }
            if let Some(playhead) = current_playhead {
                if frm == playhead && cur_bytes.saturating_sub(byte_len) > 0 {
                    continue;
                }
            }

            match kind {
                Kind::Full => {
                    let mut ram = self.ram_entries.write();
                    if let Some((frame_obj, _)) = ram.remove(&k) {
                        cur_bytes = self.used_ram_bytes.fetch_sub(byte_len, Ordering::Relaxed).saturating_sub(byte_len);
                        // Non-blocking async spill to LZ4 disk cache
                        let _ = self.spill_sender.try_send(SpillTask {
                            key: k,
                            frame: frame_obj,
                            disk_dir: dir.clone(),
                        });
                    }
                }
                Kind::Proxy => {
                    let mut proxy = self.proxy_entries.write();
                    if proxy.remove(&k).is_some() {
                        cur_bytes = self.used_ram_bytes.fetch_sub(byte_len, Ordering::Relaxed).saturating_sub(byte_len);
                    }
                }
            }
        }
    }

    pub fn get_cached_frames(&self, source_id: &str, layer: &str) -> Vec<i32> {
        let mut frames = std::collections::BTreeSet::new();

        {
            let ram = self.ram_entries.read();
            for (k, _) in ram.iter() {
                if k.0 == source_id && (layer.is_empty() || k.1 == layer) {
                    frames.insert(k.2);
                }
            }
        }

        {
            let disk = self.disk_entries.read();
            for (k, _) in disk.iter() {
                if k.0 == source_id && (layer.is_empty() || k.1 == layer) {
                    frames.insert(k.2);
                }
            }
        }

        frames.into_iter().collect()
    }

    pub fn get_ram_cached_frames(&self, source_id: &str, layer: &str) -> Vec<i32> {
        let ram = self.ram_entries.read();
        let mut frames = std::collections::BTreeSet::new();
        for (k, _) in ram.iter() {
            if k.0 == source_id && (layer.is_empty() || k.1 == layer) {
                frames.insert(k.2);
            }
        }
        frames.into_iter().collect()
    }

    pub fn get_disk_cached_frames(&self, source_id: &str, layer: &str) -> Vec<i32> {
        let disk = self.disk_entries.read();
        let mut frames = std::collections::BTreeSet::new();
        for (k, _) in disk.iter() {
            if k.0 == source_id && (layer.is_empty() || k.1 == layer) {
                frames.insert(k.2);
            }
        }
        frames.into_iter().collect()
    }

    pub fn get_cached_proxy_frames(&self, source_id: &str, layer: &str) -> Vec<i32> {
        let proxy_map = self.proxy_entries.read();
        let mut frames = std::collections::BTreeSet::new();
        for (k, _) in proxy_map.iter() {
            if k.0 == source_id && (layer.is_empty() || k.1 == layer) {
                frames.insert(k.2);
            }
        }
        frames.into_iter().collect()
    }

    pub fn evict_source(&self, source_id: &str) {
        {
            let mut ram = self.ram_entries.write();
            let keys: Vec<_> = ram.keys().filter(|k| k.0 == source_id).cloned().collect();
            for k in keys {
                if let Some((f, _)) = ram.remove(&k) {
                    self.used_ram_bytes.fetch_sub(f.data.len(), Ordering::Relaxed);
                }
            }
        }
        {
            let mut proxy = self.proxy_entries.write();
            let keys: Vec<_> = proxy.keys().filter(|k| k.0 == source_id).cloned().collect();
            for k in keys {
                if let Some((f, _, _)) = proxy.remove(&k) {
                    self.used_ram_bytes.fetch_sub(f.data.len(), Ordering::Relaxed);
                }
            }
        }
        {
            let mut disk = self.disk_entries.write();
            let keys: Vec<_> = disk.keys().filter(|k| k.0 == source_id).cloned().collect();
            for k in keys {
                if let Some(entry) = disk.remove(&k) {
                    self.used_disk_bytes.fetch_sub(entry.byte_len, Ordering::Relaxed);
                    let _ = fs::remove_file(&entry.path);
                }
            }
        }
        self.source_proxy_scales.write().remove(source_id);
    }

    pub fn clear(&self) {
        self.ram_entries.write().clear();
        self.proxy_entries.write().clear();
        self.source_proxy_scales.write().clear();
        let mut disk = self.disk_entries.write();
        for entry in disk.values() {
            let _ = fs::remove_file(&entry.path);
        }
        disk.clear();
        self.used_ram_bytes.store(0, Ordering::Relaxed);
        self.used_disk_bytes.store(0, Ordering::Relaxed);
    }
}
