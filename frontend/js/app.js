/**
 * Format Converter — Frontend Application
 * Supports bulk concurrent conversion (e.g. M4A -> MP3), folder drag-and-drop,
 * clipboard image paste, per-file target formats, real upload progress,
 * cancellation, retry, offline STORE-mode ZIP downloads, and Combine-to-PDF.
 */

const state = {
    mode: 'convert', // 'convert' | 'merge'
    activeCategory: 'popular',
    files: [],
    presets: [],
    formats: null,
    health: null,
    maxFiles: 100,
    maxFileSizeMb: 500,
    isRunning: false,
    cancelRequested: false,
    activeXhrs: new Set(),
    mergedResult: null,
};

const POPULAR_PRESET_IDS = [
    'm4a-to-mp3',
    'wav-to-mp3',
    'mp4-to-mp3',
    'heic-to-jpg',
    'png-to-jpg',
    'docx-to-pdf',
    'pdf-to-png',
    'mov-to-mp4',
];

const AUDIO_EXTS = new Set(['m4a', 'mp3', 'wav', 'flac', 'ogg', 'opus', 'aac', 'wma', 'aiff', 'aif', 'amr', 'caf', 'mka', 'ac3']);
const VIDEO_EXTS = new Set(['mp4', 'mov', 'mkv', 'avi', 'webm', 'm4v', 'flv', 'wmv', 'ts', '3gp']);
const IMAGE_EXTS = new Set(['png', 'jpg', 'jpeg', 'heic', 'heif', 'webp', 'bmp', 'gif', 'tiff', 'tif', 'ico']);
const DATA_EXTS = new Set(['json', 'yaml', 'yml', 'csv']);

const el = {
    modeConvertBtn: document.getElementById('mode-convert-btn'),
    modeMergeBtn: document.getElementById('mode-merge-btn'),
    engineStatusBtn: document.getElementById('engine-status-btn'),
    enginePopover: document.getElementById('engine-popover'),
    engineDot: document.getElementById('engine-dot'),
    engineLabel: document.getElementById('engine-label'),
    engineList: document.getElementById('engine-list'),
    engineLimits: document.getElementById('engine-limits'),
    themeToggleBtn: document.getElementById('theme-toggle-btn'),
    presetsSection: document.getElementById('presets-section'),
    categoryTabs: document.getElementById('category-tabs'),
    presetsGrid: document.getElementById('presets-grid'),
    queueSummary: document.getElementById('queue-summary'),
    addMoreBtn: document.getElementById('add-more-btn'),
    convertControls: document.getElementById('convert-controls'),
    mergeControls: document.getElementById('merge-controls'),
    mergeFilename: document.getElementById('merge-filename'),
    outputFormat: document.getElementById('output-format'),
    optionsToggleBtn: document.getElementById('options-toggle-btn'),
    optionsDrawer: document.getElementById('options-drawer'),
    optAudioBitrate: document.getElementById('opt-audio-bitrate'),
    optAudioRate: document.getElementById('opt-audio-rate'),
    optAudioNormalize: document.getElementById('opt-audio-normalize'),
    optImageQuality: document.getElementById('opt-image-quality'),
    optQualityVal: document.getElementById('opt-quality-val'),
    optImageResize: document.getElementById('opt-image-resize'),
    optImageStrip: document.getElementById('opt-image-strip'),
    optVideoRes: document.getElementById('opt-video-res'),
    optPdfDpi: document.getElementById('opt-pdf-dpi'),
    batchProgress: document.getElementById('batch-progress'),
    batchProgressText: document.getElementById('batch-progress-text'),
    batchProgressPct: document.getElementById('batch-progress-pct'),
    batchProgressBar: document.getElementById('batch-progress-bar'),
    dropArea: document.getElementById('drop-area'),
    filesList: document.getElementById('files-list'),
    fileInput: document.getElementById('file-input'),
    clearBtn: document.getElementById('clear-btn'),
    clearDoneBtn: document.getElementById('clear-done-btn'),
    retryFailedBtn: document.getElementById('retry-failed-btn'),
    downloadAllBtn: document.getElementById('download-all-btn'),
    downloadAllLabel: document.getElementById('download-all-label'),
    convertBtn: document.getElementById('convert-btn'),
    formatsReference: document.getElementById('formats-reference'),
    toastContainer: document.getElementById('toast-container'),
};

function getExt(filename) {
    const idx = filename.lastIndexOf('.');
    return idx > 0 ? filename.slice(idx + 1).toLowerCase() : '';
}

function getCategory(ext) {
    if (AUDIO_EXTS.has(ext)) return 'audio';
    if (IMAGE_EXTS.has(ext)) return 'image';
    if (VIDEO_EXTS.has(ext)) return 'video';
    if (DATA_EXTS.has(ext)) return 'data';
    return 'document';
}

function getValidOutputs(ext) {
    if (!state.formats || !state.formats.matrix) return [];
    return state.formats.matrix[ext] || [];
}

function getDefaultOutput(ext) {
    const valid = getValidOutputs(ext);
    if (!valid.length) return '';
    const globalTarget = el.outputFormat.value;
    if (globalTarget && valid.includes(globalTarget)) return globalTarget;
    const suggested = state.formats?.defaults?.[ext];
    if (suggested && valid.includes(suggested)) return suggested;
    return valid[0];
}

async function init() {
    setupEvents();
    await Promise.all([loadHealth(), loadFormats(), loadPresets()]);
    renderPresets();
    populateGlobalFormatSelect();
    renderFormatsReference();
    render();
}

async function loadHealth() {
    try {
        const res = await fetch('/api/health');
        if (!res.ok) throw new Error('Health check failed');
        state.health = await res.json();
        renderEngineStatus();
    } catch {
        el.engineDot.className = 'status-dot err';
        el.engineLabel.textContent = 'Offline';
    }
}

async function loadFormats() {
    try {
        const res = await fetch('/api/formats');
        if (!res.ok) throw new Error('Failed to load formats');
        state.formats = await res.json();
        if (state.formats.limits) {
            state.maxFiles = state.formats.limits.max_files_per_batch || 100;
            state.maxFileSizeMb = state.formats.limits.max_file_size_mb || 500;
        }
        renderEngineStatus();
    } catch (err) {
        toast('Could not load supported formats from server', 'error');
        console.error(err);
    }
}

async function loadPresets() {
    try {
        const res = await fetch('/api/presets');
        if (!res.ok) throw new Error('Failed to load presets');
        const data = await res.json();
        state.presets = data.presets || [];
    } catch (err) {
        console.error(err);
    }
}

function renderEngineStatus() {
    if (!state.health) return;
    const engines = state.health.engines || {};
    const allOk = engines.ffmpeg && engines.libreoffice && engines.poppler;

    el.engineDot.className = `status-dot ${allOk ? 'ok' : 'warn'}`;
    el.engineLabel.textContent = allOk ? 'Ready' : 'Partial';

    const items = [
        ['FFmpeg (Audio/Video)', !!engines.ffmpeg],
        ['Pillow (Images/HEIC)', !!engines.pillow],
        ['LibreOffice (Docs)', !!engines.libreoffice],
        ['Poppler (PDF → Image)', !!engines.poppler],
    ];

    el.engineList.innerHTML = items.map(([label, ok]) => `
        <li class="engine-row">
            <span>${esc(label)}</span>
            <span class="engine-state ${ok ? 'on' : 'off'}">${ok ? 'OK' : 'Missing'}</span>
        </li>
    `).join('');

    el.engineLimits.textContent = `v${state.health.version || '2.0'} · Max ${state.maxFiles} files · ${state.maxFileSizeMb} MB/file`;
}

function renderPresets() {
    let list = state.presets;
    if (state.activeCategory === 'popular') {
        list = POPULAR_PRESET_IDS
            .map(id => state.presets.find(p => p.id === id))
            .filter(Boolean);
    } else {
        list = state.presets.filter(p => p.category === state.activeCategory);
    }

    el.presetsGrid.innerHTML = list.map(p => `
        <button type="button"
                class="preset-chip"
                data-id="${esc(p.id)}"
                ${!p.available ? `disabled title="${esc(p.reason || 'Unavailable')}"` : ''}>
            <span>${esc(p.from.toUpperCase())}</span>
            <span class="arrow">→</span>
            <span>${esc(p.to.toUpperCase())}</span>
        </button>
    `).join('');

    el.presetsGrid.querySelectorAll('.preset-chip:not(:disabled)').forEach(btn => {
        btn.onclick = () => {
            const preset = state.presets.find(p => p.id === btn.dataset.id);
            if (!preset) return;

            el.outputFormat.value = preset.to;
            // If matching pending files are already queued, update their target immediately
            let updated = 0;
            state.files.forEach(item => {
                if (item.status === 'pending' && getValidOutputs(item.ext).includes(preset.to)) {
                    item.targetFormat = preset.to;
                    updated++;
                }
            });

            if (updated > 0) {
                render();
                toast(`Set ${updated} file(s) to ${preset.to.toUpperCase()}`, 'info');
            } else {
                const accept = preset.from === 'heic' ? '.heic,.heif' : `.${preset.from}`;
                el.fileInput.accept = accept;
                el.fileInput.click();
            }
        };
    });
}

function populateGlobalFormatSelect() {
    if (!state.formats) return;

    const groups = [
        { label: 'Audio', formats: state.formats.audio?.available ? state.formats.audio.output : [] },
        { label: 'Images', formats: state.formats.image?.output || [] },
        { label: 'Documents & Data', formats: ['pdf', 'docx', 'odt', 'txt', 'rtf', 'html', 'xlsx', 'csv', 'json', 'yaml'].filter(f => (state.formats.document?.output || []).includes(f)) },
        { label: 'Video', formats: state.formats.video?.available ? ['mp4', 'webm', 'gif'] : [] },
    ];

    const seen = new Set();
    let html = '<option value="">Auto / Per-file</option>';
    for (const grp of groups) {
        const items = grp.formats.filter(f => {
            if (seen.has(f)) return false;
            seen.add(f);
            return true;
        });
        if (!items.length) continue;
        html += `<optgroup label="${esc(grp.label)}">`;
        for (const fmt of items) {
            html += `<option value="${esc(fmt)}">${esc(fmt.toUpperCase())}</option>`;
        }
        html += '</optgroup>';
    }
    el.outputFormat.innerHTML = html;
}

function renderFormatsReference() {
    if (!state.formats) return;
    const cards = [
        {
            title: 'Audio (Bulk FFmpeg)',
            body: `In: <code>${state.formats.audio.input.join(', ')}</code><br>Out: <code>${state.formats.audio.output.join(', ')}</code>`,
        },
        {
            title: 'Images (EXIF Auto-Rotate)',
            body: `In: <code>${state.formats.image.input.join(', ')}</code><br>Out: <code>${state.formats.image.output.join(', ')}</code>`,
        },
        {
            title: 'Documents & PDF',
            body: `Office/MD/Text → <code>pdf, docx, odt, txt, rtf, html</code><br>PDF → <code>png, jpg</code> · Merge PDFs &amp; images`,
        },
        {
            title: 'Video & Structured Data',
            body: `Video → <code>mp4, webm, gif</code> or extract audio (<code>mp3, wav…</code>)<br>Data: <code>json ↔ yaml, csv ↔ xlsx/json</code>`,
        },
    ];

    el.formatsReference.innerHTML = cards.map(c => `
        <div>
            <div class="format-card-title">${esc(c.title)}</div>
            <div class="format-card-body">${c.body}</div>
        </div>
    `).join('');
}

function setupEvents() {
    // Mode switch
    el.modeConvertBtn.onclick = () => switchMode('convert');
    el.modeMergeBtn.onclick = () => switchMode('merge');

    // Theme toggle
    el.themeToggleBtn.onclick = () => {
        const current = document.documentElement.getAttribute('data-theme');
        const next = current === 'dark' ? 'light' : 'dark';
        document.documentElement.setAttribute('data-theme', next);
        localStorage.setItem('fc_theme', next);
    };

    // Engine status popover
    el.engineStatusBtn.onclick = (e) => {
        e.stopPropagation();
        const isOpen = !el.enginePopover.hidden;
        el.enginePopover.hidden = isOpen;
        el.engineStatusBtn.setAttribute('aria-expanded', String(!isOpen));
    };

    document.addEventListener('click', (e) => {
        if (!el.enginePopover.hidden && !el.enginePopover.contains(e.target) && e.target !== el.engineStatusBtn) {
            el.enginePopover.hidden = true;
            el.engineStatusBtn.setAttribute('aria-expanded', 'false');
        }
    });

    // Preset category tabs
    el.categoryTabs.querySelectorAll('.cat-tab').forEach(tab => {
        tab.onclick = () => {
            state.activeCategory = tab.dataset.cat;
            el.categoryTabs.querySelectorAll('.cat-tab').forEach(t => t.classList.toggle('active', t === tab));
            renderPresets();
        };
    });

    // Options drawer
    el.optionsToggleBtn.onclick = () => {
        const willOpen = el.optionsDrawer.hidden;
        el.optionsDrawer.hidden = !willOpen;
        el.optionsToggleBtn.classList.toggle('active', willOpen);
        el.optionsToggleBtn.setAttribute('aria-expanded', String(willOpen));
    };

    el.optImageQuality.oninput = () => {
        el.optQualityVal.textContent = el.optImageQuality.value;
    };

    // Global output format change updates all compatible pending items
    el.outputFormat.onchange = () => {
        const target = el.outputFormat.value;
        if (target) {
            state.files.forEach(item => {
                if (item.status === 'pending' && getValidOutputs(item.ext).includes(target)) {
                    item.targetFormat = target;
                }
            });
        }
        render();
    };

    // File browsing
    el.addMoreBtn.onclick = () => openFilePicker();
    el.fileInput.onchange = (e) => {
        if (e.target.files?.length) {
            addFiles(Array.from(e.target.files));
        }
        e.target.value = '';
    };

    // Drag & drop (including folders!)
    let dragCounter = 0;
    el.dropArea.addEventListener('dragenter', (e) => {
        e.preventDefault();
        dragCounter++;
        el.dropArea.classList.add('drag-over');
    });
    el.dropArea.addEventListener('dragover', (e) => {
        e.preventDefault();
    });
    el.dropArea.addEventListener('dragleave', (e) => {
        e.preventDefault();
        dragCounter = Math.max(0, dragCounter - 1);
        if (dragCounter === 0) el.dropArea.classList.remove('drag-over');
    });
    el.dropArea.addEventListener('drop', async (e) => {
        e.preventDefault();
        dragCounter = 0;
        el.dropArea.classList.remove('drag-over');

        const dropped = await extractDroppedFiles(e.dataTransfer);
        if (dropped.length) addFiles(dropped);
    });

    // Clipboard paste (images)
    document.addEventListener('paste', (e) => {
        const items = e.clipboardData?.items;
        if (!items) return;
        const pasted = [];
        for (const item of items) {
            if (item.kind === 'file') {
                const file = item.getAsFile();
                if (file) {
                    const ext = file.type.split('/')[1]?.replace('jpeg', 'jpg') || 'png';
                    const named = file.name && file.name !== 'image.png'
                        ? file
                        : new File([file], `pasted_${Date.now()}.${ext}`, { type: file.type });
                    pasted.push(named);
                }
            }
        }
        if (pasted.length) {
            addFiles(pasted);
            toast(`Pasted ${pasted.length} file(s) from clipboard`, 'info');
        }
    });

    // Footer actions
    el.clearBtn.onclick = clearAll;
    el.clearDoneBtn.onclick = clearCompleted;
    el.retryFailedBtn.onclick = retryFailed;
    el.downloadAllBtn.onclick = downloadAll;
    el.convertBtn.onclick = () => {
        if (state.isRunning) {
            cancelBatch();
        } else if (state.mode === 'merge') {
            runMergePdf();
        } else {
            runBatchConvert();
        }
    };
}

function openFilePicker() {
    if (state.mode === 'merge') {
        el.fileInput.accept = '.pdf,.jpg,.jpeg,.png,.heic,.heif,.webp,.bmp,.tiff,.tif,.gif';
    } else {
        el.fileInput.accept = '';
    }
    el.fileInput.click();
}

function switchMode(newMode) {
    if (state.mode === newMode || state.isRunning) return;
    state.mode = newMode;
    state.mergedResult = null;

    el.modeConvertBtn.classList.toggle('active', newMode === 'convert');
    el.modeMergeBtn.classList.toggle('active', newMode === 'merge');

    el.presetsSection.hidden = newMode !== 'convert';
    el.convertControls.hidden = newMode !== 'convert';
    el.mergeControls.hidden = newMode !== 'merge';
    if (newMode === 'merge') {
        el.optionsDrawer.hidden = true;
        el.optionsToggleBtn.classList.remove('active');
    }

    render();
}

async function extractDroppedFiles(dataTransfer) {
    const items = dataTransfer.items;
    if (!items || !items.length || typeof items[0].webkitGetAsEntry !== 'function') {
        return Array.from(dataTransfer.files || []);
    }

    const files = [];
    async function traverse(entry) {
        if (!entry) return;
        if (entry.isFile) {
            await new Promise((resolve) => {
                entry.file(
                    (f) => {
                        if (!f.name.startsWith('.')) files.push(f);
                        resolve();
                    },
                    () => resolve()
                );
            });
        } else if (entry.isDirectory) {
            const reader = entry.createReader();
            let batch;
            do {
                batch = await new Promise((resolve) => reader.readEntries(resolve, () => resolve([])));
                for (const child of batch) {
                    await traverse(child);
                }
            } while (batch.length > 0);
        }
    }

    const entries = [];
    for (const item of items) {
        const entry = item.webkitGetAsEntry();
        if (entry) entries.push(entry);
    }
    for (const entry of entries) {
        await traverse(entry);
    }
    return files;
}

function addFiles(incoming) {
    const remainingSlots = state.maxFiles - state.files.length;
    if (remainingSlots <= 0) {
        toast(`Queue limit reached (${state.maxFiles} files). Clear finished files first.`, 'error');
        return;
    }

    const maxBytes = state.maxFileSizeMb * 1024 * 1024;
    let added = 0;
    let skippedUnsupported = 0;
    let skippedTooLarge = 0;

    for (const file of incoming) {
        if (added >= remainingSlots) break;

        if (file.size > maxBytes) {
            skippedTooLarge++;
            continue;
        }

        const ext = getExt(file.name);
        if (state.mode === 'merge') {
            if (ext !== 'pdf' && !IMAGE_EXTS.has(ext)) {
                skippedUnsupported++;
                continue;
            }
        } else {
            const validOutputs = getValidOutputs(ext);
            if (!validOutputs.length) {
                skippedUnsupported++;
                continue;
            }
        }

        state.files.push({
            id: `${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`,
            file,
            name: file.name,
            size: file.size,
            ext,
            category: getCategory(ext),
            targetFormat: state.mode === 'merge' ? 'pdf' : getDefaultOutput(ext),
            status: 'pending', // 'pending' | 'uploading' | 'converting' | 'done' | 'error'
            progress: 0,
            error: null,
            result: null,
        });
        added++;
    }

    state.mergedResult = null;
    render();

    if (skippedTooLarge) {
        toast(`${skippedTooLarge} file(s) skipped (exceeds ${state.maxFileSizeMb} MB limit)`, 'error');
    }
    if (skippedUnsupported) {
        const msg = state.mode === 'merge'
            ? `${skippedUnsupported} file(s) skipped (Combine to PDF accepts PDFs and images)`
            : `${skippedUnsupported} unsupported file(s) skipped`;
        toast(msg, 'error');
    }
    if (incoming.length > remainingSlots && added > 0) {
        toast(`Added ${added} file(s) (queue limit: ${state.maxFiles})`, 'info');
    }
}

function render() {
    const totalSize = state.files.reduce((sum, f) => sum + f.size, 0);
    const hasFiles = state.files.length > 0;

    el.addMoreBtn.hidden = !hasFiles || state.isRunning;
    el.queueSummary.textContent = hasFiles
        ? `${state.files.length} file${state.files.length === 1 ? '' : 's'} · ${formatSize(totalSize)}`
        : 'No files added';

    if (!hasFiles) {
        const title = state.mode === 'merge'
            ? 'Drop PDFs or images to combine'
            : 'Drop files or folders here';
        const sub = state.mode === 'merge'
            ? 'Combine multiple PDFs, JPGs, PNGs, or HEIC photos into one ordered PDF.'
            : 'Convert M4A → MP3 in bulk, HEIC → JPG, DOCX/PPTX → PDF, videos, and more.';

        el.filesList.innerHTML = `
            <div class="drop-empty" id="drop-empty-trigger">
                <div class="drop-empty-icon">
                    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
                        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                        <polyline points="17 8 12 3 7 8" />
                        <line x1="12" y1="3" x2="12" y2="15" />
                    </svg>
                </div>
                <div class="drop-empty-title">${title}</div>
                <div class="drop-empty-sub">${sub}</div>
                <button type="button" class="btn btn-secondary btn-sm" id="browse-files-btn">Browse files</button>
                <div class="drop-empty-hint">Up to ${state.maxFiles} files · ${state.maxFileSizeMb} MB per file · Paste images with Ctrl/Cmd+V</div>
            </div>
        `;

        const trigger = document.getElementById('drop-empty-trigger');
        if (trigger) trigger.onclick = () => openFilePicker();
        updateActionButtons();
        return;
    }

    el.filesList.innerHTML = state.files.map((item, idx) => renderFileRow(item, idx)).join('');
    bindRowEvents();
    updateActionButtons();
}

function renderFileRow(item, idx) {
    const validOutputs = getValidOutputs(item.ext);
    const displayName = item.status === 'done' && item.result ? item.result.name : item.name;

    let sizeHtml = `<span class="mono">${formatSize(item.size)}</span>`;
    if (item.status === 'done' && item.result) {
        const outSize = item.result.blob.size;
        const delta = Math.round(((outSize - item.size) / Math.max(1, item.size)) * 100);
        const deltaStr = delta === 0 ? '0%' : `${delta > 0 ? '+' : ''}${delta}%`;
        sizeHtml = `<span class="size-delta ${delta < 0 ? 'saved' : ''}">${formatSize(item.size)} → ${formatSize(outSize)} (${deltaStr})</span>`;
    }

    let progressHtml = '';
    if (item.status === 'uploading') {
        progressHtml = `<div class="row-progress"><div class="row-progress-fill" style="width:${item.progress}%"></div></div>`;
    } else if (item.status === 'converting') {
        progressHtml = `<div class="row-progress"><div class="row-progress-fill indeterminate"></div></div>`;
    }

    let targetControlHtml = '';
    if (state.mode === 'convert') {
        const disabled = item.status !== 'pending' || state.isRunning ? 'disabled' : '';
        const options = validOutputs.map(fmt =>
            `<option value="${esc(fmt)}" ${item.targetFormat === fmt ? 'selected' : ''}>${esc(fmt.toUpperCase())}</option>`
        ).join('');

        targetControlHtml = `
            <div class="file-target">
                <span class="mono" style="color:var(--text-muted);font-size:0.75rem;">→</span>
                <select class="row-format-select" data-id="${item.id}" ${disabled} aria-label="Target format for ${esc(item.name)}">
                    ${options}
                </select>
                <span class="status-chip ${item.status}">${statusLabel(item)}</span>
            </div>
        `;
    } else {
        targetControlHtml = `
            <div class="file-target">
                <span class="status-chip pending">#${idx + 1}</span>
            </div>
        `;
    }

    let actionsHtml = '';
    if (state.mode === 'merge') {
        actionsHtml = `
            <button type="button" class="row-btn move-up" data-idx="${idx}" ${idx === 0 || state.isRunning ? 'disabled' : ''} title="Move up" aria-label="Move up">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="m18 15-6-6-6 6"/></svg>
            </button>
            <button type="button" class="row-btn move-down" data-idx="${idx}" ${idx === state.files.length - 1 || state.isRunning ? 'disabled' : ''} title="Move down" aria-label="Move down">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="m6 9 6 6 6-6"/></svg>
            </button>
        `;
    } else {
        if (item.status === 'done' && item.result) {
            actionsHtml += `
                <button type="button" class="row-btn download" data-id="${item.id}" title="Download" aria-label="Download ${esc(displayName)}">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
                </button>
            `;
        } else if (item.status === 'error' && !state.isRunning) {
            actionsHtml += `
                <button type="button" class="row-btn retry-one" data-id="${item.id}" title="Retry" aria-label="Retry ${esc(item.name)}">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/></svg>
                </button>
            `;
        }
    }

    actionsHtml += `
        <button type="button" class="row-btn remove" data-id="${item.id}" ${state.isRunning ? 'disabled' : ''} title="Remove" aria-label="Remove ${esc(item.name)}">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg>
        </button>
    `;

    return `
        <div class="file-row ${item.status === 'error' ? 'is-error' : ''}" data-id="${item.id}">
            <span class="ext-badge ${item.category}">${esc(item.ext)}</span>
            <div class="file-main">
                <div class="file-name" title="${esc(displayName)}">${esc(displayName)}</div>
                <div class="file-meta">${sizeHtml}</div>
                ${item.error ? `<div class="file-error-msg">${esc(item.error)}</div>` : ''}
                ${progressHtml}
            </div>
            ${targetControlHtml}
            <div class="file-actions">${actionsHtml}</div>
        </div>
    `;
}

function bindRowEvents() {
    el.filesList.querySelectorAll('.row-format-select').forEach(sel => {
        sel.onchange = () => {
            const item = state.files.find(f => f.id === sel.dataset.id);
            if (item) item.targetFormat = sel.value;
            updateActionButtons();
        };
    });

    el.filesList.querySelectorAll('.row-btn.download').forEach(btn => {
        btn.onclick = () => downloadSingle(btn.dataset.id);
    });

    el.filesList.querySelectorAll('.row-btn.retry-one').forEach(btn => {
        btn.onclick = () => {
            const item = state.files.find(f => f.id === btn.dataset.id);
            if (!item) return;
            item.status = 'pending';
            item.error = null;
            item.progress = 0;
            render();
            runBatchConvert([item]);
        };
    });

    el.filesList.querySelectorAll('.row-btn.remove').forEach(btn => {
        btn.onclick = () => {
            state.files = state.files.filter(f => f.id !== btn.dataset.id);
            state.mergedResult = null;
            render();
        };
    });

    el.filesList.querySelectorAll('.row-btn.move-up').forEach(btn => {
        btn.onclick = () => {
            const i = Number(btn.dataset.idx);
            if (i > 0) {
                [state.files[i - 1], state.files[i]] = [state.files[i], state.files[i - 1]];
                state.mergedResult = null;
                render();
            }
        };
    });

    el.filesList.querySelectorAll('.row-btn.move-down').forEach(btn => {
        btn.onclick = () => {
            const i = Number(btn.dataset.idx);
            if (i < state.files.length - 1) {
                [state.files[i], state.files[i + 1]] = [state.files[i + 1], state.files[i]];
                state.mergedResult = null;
                render();
            }
        };
    });
}

function statusLabel(item) {
    switch (item.status) {
        case 'pending': return 'Queued';
        case 'uploading': return `Upload ${item.progress}%`;
        case 'converting': return 'Converting…';
        case 'done': return 'Done';
        case 'error': return 'Failed';
        default: return item.status;
    }
}

function updateActionButtons() {
    const total = state.files.length;
    const pending = state.files.filter(f => f.status === 'pending' && f.targetFormat).length;
    const done = state.files.filter(f => f.status === 'done' && f.result).length;
    const failed = state.files.filter(f => f.status === 'error').length;

    el.clearBtn.disabled = total === 0 || state.isRunning;
    el.clearDoneBtn.hidden = state.mode !== 'convert' || done === 0 || state.isRunning;
    el.retryFailedBtn.hidden = state.mode !== 'convert' || failed === 0 || state.isRunning;
    if (failed > 0) {
        el.retryFailedBtn.textContent = `Retry failed (${failed})`;
    }

    if (state.mode === 'merge') {
        el.downloadAllBtn.hidden = !state.mergedResult || state.isRunning;
        if (state.mergedResult) {
            el.downloadAllLabel.textContent = `Download ${state.mergedResult.name}`;
        }
        el.convertBtn.classList.toggle('is-cancel', state.isRunning);
        el.convertBtn.disabled = !state.isRunning && total === 0;
        el.convertBtn.textContent = state.isRunning
            ? 'Cancel'
            : (total > 0 ? `Combine ${total} file${total === 1 ? '' : 's'} to PDF` : 'Combine to PDF');
        return;
    }

    el.downloadAllBtn.hidden = done === 0 || state.isRunning;
    if (done === 1) {
        el.downloadAllLabel.textContent = 'Download file';
    } else if (done > 1) {
        el.downloadAllLabel.textContent = `Download ZIP (${done})`;
    }

    el.convertBtn.classList.toggle('is-cancel', state.isRunning);
    if (state.isRunning) {
        el.convertBtn.disabled = false;
        el.convertBtn.textContent = 'Cancel';
    } else {
        el.convertBtn.disabled = pending === 0;
        el.convertBtn.textContent = pending > 0
            ? `Convert ${pending} file${pending === 1 ? '' : 's'}`
            : 'Convert';
    }
}

function buildConvertFormData(item) {
    const fd = new FormData();
    fd.append('file', item.file);
    fd.append('output_format', item.targetFormat);
    fd.append('quality', el.optImageQuality.value || '90');
    if (el.optImageResize.value) {
        fd.append('max_dimension', el.optImageResize.value);
    }
    fd.append('strip_metadata', String(el.optImageStrip.checked));
    fd.append('audio_bitrate', el.optAudioBitrate.value || '192k');
    if (el.optAudioRate.value) {
        fd.append('audio_sample_rate', el.optAudioRate.value);
    }
    fd.append('audio_normalize', String(el.optAudioNormalize.checked));
    if (el.optVideoRes.value) {
        fd.append('video_resolution', el.optVideoRes.value);
    }
    fd.append('pdf_dpi', el.optPdfDpi.value || '150');
    return fd;
}

function uploadWithProgress(url, formData, onProgress) {
    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        state.activeXhrs.add(xhr);

        xhr.open('POST', url, true);
        xhr.responseType = 'blob';

        xhr.upload.onprogress = (e) => {
            if (e.lengthComputable && onProgress) {
                const pct = Math.min(99, Math.round((e.loaded / e.total) * 100));
                onProgress(pct, false);
            }
        };

        xhr.upload.onload = () => {
            if (onProgress) onProgress(100, true);
        };

        xhr.onload = async () => {
            state.activeXhrs.delete(xhr);
            if (xhr.status >= 200 && xhr.status < 300) {
                const encodedName = xhr.getResponseHeader('X-Output-Filename');
                let filename = encodedName ? decodeURIComponent(encodedName) : null;
                if (!filename) {
                    const disp = xhr.getResponseHeader('Content-Disposition') || '';
                    const match = disp.match(/filename\*=UTF-8''([^;]+)|filename="([^"]+)"/i);
                    if (match) filename = decodeURIComponent(match[1] || match[2]);
                }
                resolve({ blob: xhr.response, filename });
                return;
            }

            let detail = `Server error (${xhr.status})`;
            try {
                const text = await xhr.response.text();
                const parsed = JSON.parse(text);
                if (parsed.detail) detail = parsed.detail;
            } catch { /* fallback to status */ }
            reject(new Error(detail));
        };

        xhr.onerror = () => {
            state.activeXhrs.delete(xhr);
            reject(new Error('Network error — check connection to server'));
        };

        xhr.onabort = () => {
            state.activeXhrs.delete(xhr);
            reject(new Error('Cancelled'));
        };

        xhr.send(formData);
    });
}

async function runBatchConvert(subset = null) {
    const queue = (subset || state.files).filter(f => f.status === 'pending' && f.targetFormat);
    if (!queue.length) return;

    state.isRunning = true;
    state.cancelRequested = false;

    const total = queue.length;
    let completed = 0;
    let succeeded = 0;
    let failed = 0;
    let cursor = 0;

    // Match Pi 5 backend pools: 3 for pure images, 2 for audio/video/mixed
    const allImages = queue.every(f => f.category === 'image');
    const concurrency = Math.min(total, allImages ? 3 : 2);

    const updateBatchBar = () => {
        const pct = Math.round((completed / total) * 100);
        el.batchProgress.hidden = false;
        el.batchProgressText.textContent = `Processing ${Math.min(completed + 1, total)} of ${total} · ${succeeded} done${failed ? ` · ${failed} failed` : ''}`;
        el.batchProgressPct.textContent = `${pct}%`;
        el.batchProgressBar.style.width = `${pct}%`;
    };

    updateBatchBar();
    render();

    async function worker() {
        while (!state.cancelRequested) {
            const idx = cursor++;
            if (idx >= queue.length) break;

            const item = queue[idx];
            item.status = 'uploading';
            item.progress = 0;
            item.error = null;
            render();

            try {
                const fd = buildConvertFormData(item);
                const { blob, filename } = await uploadWithProgress('/api/convert', fd, (pct, uploadDone) => {
                    item.progress = pct;
                    item.status = uploadDone ? 'converting' : 'uploading';
                    patchRowStatus(item);
                });

                const fallbackName = `${item.name.replace(/\.[^/.]+$/, '')}.${item.targetFormat}`;
                item.status = 'done';
                item.progress = 100;
                item.result = { name: filename || fallbackName, blob };
                succeeded++;
            } catch (err) {
                if (state.cancelRequested && err.message === 'Cancelled') {
                    item.status = 'pending';
                    item.progress = 0;
                } else {
                    item.status = 'error';
                    item.error = err.message || 'Conversion failed';
                    failed++;
                }
            }

            completed++;
            updateBatchBar();
            render();
        }
    }

    await Promise.all(Array.from({ length: concurrency }, () => worker()));

    state.isRunning = false;
    el.batchProgress.hidden = true;
    render();

    if (state.cancelRequested) {
        toast(`Cancelled (${succeeded} completed)`, 'info');
    } else if (failed === 0 && succeeded > 0) {
        toast(`Converted ${succeeded} file${succeeded === 1 ? '' : 's'}`, 'success');
    } else if (succeeded > 0 && failed > 0) {
        toast(`Converted ${succeeded}, ${failed} failed — see details inline`, 'error');
    } else if (failed > 0) {
        toast(`${failed} file${failed === 1 ? '' : 's'} failed to convert`, 'error');
    }
}

async function runMergePdf() {
    if (!state.files.length) return;

    state.isRunning = true;
    state.cancelRequested = false;
    state.mergedResult = null;
    el.batchProgress.hidden = false;
    el.batchProgressText.textContent = `Combining ${state.files.length} files into PDF…`;
    el.batchProgressPct.textContent = '0%';
    el.batchProgressBar.style.width = '0%';
    render();

    try {
        const fd = new FormData();
        state.files.forEach(item => fd.append('files', item.file));
        fd.append('output_name', (el.mergeFilename.value || 'combined').trim());

        const { blob, filename } = await uploadWithProgress('/api/merge-pdf', fd, (pct, uploadDone) => {
            el.batchProgressPct.textContent = uploadDone ? 'Building…' : `${pct}%`;
            el.batchProgressBar.style.width = `${pct}%`;
        });

        const name = filename || `${(el.mergeFilename.value || 'combined').trim()}.pdf`;
        state.mergedResult = { name, blob };
        triggerDownload(blob, name);
        toast(`Created ${name} (${formatSize(blob.size)})`, 'success');
    } catch (err) {
        if (!state.cancelRequested) {
            toast(err.message || 'Failed to merge PDF', 'error');
        }
    } finally {
        state.isRunning = false;
        el.batchProgress.hidden = true;
        render();
    }
}

function cancelBatch() {
    state.cancelRequested = true;
    for (const xhr of state.activeXhrs) {
        xhr.abort();
    }
    state.activeXhrs.clear();
}

function patchRowStatus(item) {
    const row = el.filesList.querySelector(`.file-row[data-id="${item.id}"]`);
    if (!row) return;
    const chip = row.querySelector('.status-chip');
    if (chip) {
        chip.className = `status-chip ${item.status}`;
        chip.textContent = statusLabel(item);
    }
    const bar = row.querySelector('.row-progress-fill');
    if (bar) {
        if (item.status === 'converting') {
            bar.classList.add('indeterminate');
        } else {
            bar.classList.remove('indeterminate');
            bar.style.width = `${item.progress}%`;
        }
    }
}

function triggerDownload(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
}

function downloadSingle(id) {
    const item = state.files.find(f => f.id === id);
    if (!item?.result) return;
    triggerDownload(item.result.blob, item.result.name);
}

async function downloadAll() {
    if (state.mode === 'merge') {
        if (state.mergedResult) {
            triggerDownload(state.mergedResult.blob, state.mergedResult.name);
        }
        return;
    }

    const done = state.files.filter(f => f.status === 'done' && f.result);
    if (!done.length) return;
    if (done.length === 1) {
        triggerDownload(done[0].result.blob, done[0].result.name);
        return;
    }

    el.downloadAllBtn.disabled = true;
    el.downloadAllLabel.textContent = 'Packaging ZIP…';

    try {
        const entries = done.map(f => ({ name: f.result.name, blob: f.result.blob }));
        const zipBlob = await window.SimpleZip.createZipBlob(entries);
        const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
        triggerDownload(zipBlob, `converted_${stamp}.zip`);
        toast(`Downloaded ${done.length} files as ZIP`, 'success');
    } catch (err) {
        console.error(err);
        toast('Failed to create ZIP archive', 'error');
    } finally {
        el.downloadAllBtn.disabled = false;
        updateActionButtons();
    }
}

function retryFailed() {
    const failedItems = state.files.filter(f => f.status === 'error');
    if (!failedItems.length) return;
    failedItems.forEach(item => {
        item.status = 'pending';
        item.error = null;
        item.progress = 0;
    });
    render();
    runBatchConvert(failedItems);
}

function clearCompleted() {
    state.files = state.files.filter(f => f.status !== 'done');
    render();
}

function clearAll() {
    if (!state.files.length || state.isRunning) return;
    state.files = [];
    state.mergedResult = null;
    render();
}

function formatSize(bytes) {
    if (!bytes) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB'];
    const i = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
    return `${(bytes / Math.pow(1024, i)).toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function esc(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function toast(message, type = 'info') {
    const node = document.createElement('div');
    node.className = `toast ${type}`;
    node.textContent = message;
    el.toastContainer.appendChild(node);
    setTimeout(() => {
        node.style.opacity = '0';
        node.style.transition = 'opacity 0.2s ease';
        setTimeout(() => node.remove(), 220);
    }, 3600);
}

document.addEventListener('DOMContentLoaded', init);
