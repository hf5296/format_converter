/**
 * Minimal zero-dependency STORE-mode ZIP builder with CRC-32 and UTF-8 filename support.
 * Ideal for already-compressed media (MP3, JPG, PNG, WebP, MP4, PDF): fast, low-RAM,
 * works 100% offline without external CDNs, and preserves Unicode/Arabic filenames.
 */
(function (global) {
    'use strict';

    const CRC_TABLE = new Uint32Array(256);
    for (let i = 0; i < 256; i++) {
        let c = i;
        for (let k = 0; k < 8; k++) {
            c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
        }
        CRC_TABLE[i] = c >>> 0;
    }

    function crc32(bytes) {
        let crc = 0xffffffff;
        for (let i = 0; i < bytes.length; i++) {
            crc = CRC_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
        }
        return (crc ^ 0xffffffff) >>> 0;
    }

    function dosDateTime(date) {
        const year = Math.max(1980, date.getFullYear()) - 1980;
        const dosTime =
            ((date.getHours() & 0x1f) << 11) |
            ((date.getMinutes() & 0x3f) << 5) |
            ((date.getSeconds() >> 1) & 0x1f);
        const dosDate =
            ((year & 0x7f) << 9) |
            (((date.getMonth() + 1) & 0x0f) << 5) |
            (date.getDate() & 0x1f);
        return { dosTime, dosDate };
    }

    function deduplicateFilename(name, used) {
        const lower = name.toLowerCase();
        if (!used.has(lower)) {
            used.add(lower);
            return name;
        }
        const dot = name.lastIndexOf('.');
        const stem = dot > 0 ? name.slice(0, dot) : name;
        const ext = dot > 0 ? name.slice(dot) : '';
        let n = 1;
        while (true) {
            const candidate = `${stem} (${n})${ext}`;
            if (!used.has(candidate.toLowerCase())) {
                used.add(candidate.toLowerCase());
                return candidate;
            }
            n++;
        }
    }

    /**
     * Build a ZIP Blob from an array of { name: string, blob: Blob }.
     */
    async function createZipBlob(entries) {
        const encoder = new TextEncoder();
        const now = dosDateTime(new Date());
        const usedNames = new Set();

        const localParts = [];
        const centralParts = [];
        let offset = 0;

        for (const entry of entries) {
            const uniqueName = deduplicateFilename(entry.name, usedNames);
            const nameBytes = encoder.encode(uniqueName);
            const data = new Uint8Array(await entry.blob.arrayBuffer());
            const crc = crc32(data);
            const size = data.length;

            // Local file header (30 bytes + filename)
            const localHeader = new Uint8Array(30 + nameBytes.length);
            const lv = new DataView(localHeader.buffer);
            lv.setUint32(0, 0x04034b50, true); // signature
            lv.setUint16(4, 20, true);         // version needed (2.0)
            lv.setUint16(6, 0x0800, true);     // UTF-8 filename flag (bit 11)
            lv.setUint16(8, 0, true);          // compression: STORE (0)
            lv.setUint16(10, now.dosTime, true);
            lv.setUint16(12, now.dosDate, true);
            lv.setUint32(14, crc, true);
            lv.setUint32(18, size, true);
            lv.setUint32(22, size, true);
            lv.setUint16(26, nameBytes.length, true);
            lv.setUint16(28, 0, true);
            localHeader.set(nameBytes, 30);

            localParts.push(localHeader, data);

            // Central directory header (46 bytes + filename)
            const centralHeader = new Uint8Array(46 + nameBytes.length);
            const cv = new DataView(centralHeader.buffer);
            cv.setUint32(0, 0x02014b50, true); // signature
            cv.setUint16(4, 20, true);         // version made by
            cv.setUint16(6, 20, true);         // version needed
            cv.setUint16(8, 0x0800, true);     // UTF-8 flag
            cv.setUint16(10, 0, true);         // STORE
            cv.setUint16(12, now.dosTime, true);
            cv.setUint16(14, now.dosDate, true);
            cv.setUint32(16, crc, true);
            cv.setUint32(20, size, true);
            cv.setUint32(24, size, true);
            cv.setUint16(28, nameBytes.length, true);
            cv.setUint16(30, 0, true);
            cv.setUint16(32, 0, true);
            cv.setUint16(34, 0, true);
            cv.setUint16(36, 0, true);
            cv.setUint32(38, 0, true);
            cv.setUint32(42, offset, true);
            centralHeader.set(nameBytes, 46);

            centralParts.push(centralHeader);
            offset += localHeader.length + size;
        }

        let centralSize = 0;
        for (const part of centralParts) centralSize += part.length;

        // End of central directory record (22 bytes)
        const eocd = new Uint8Array(22);
        const ev = new DataView(eocd.buffer);
        ev.setUint32(0, 0x06054b50, true);
        ev.setUint16(4, 0, true);
        ev.setUint16(6, 0, true);
        ev.setUint16(8, entries.length, true);
        ev.setUint16(10, entries.length, true);
        ev.setUint32(12, centralSize, true);
        ev.setUint32(16, offset, true);
        ev.setUint16(20, 0, true);

        return new Blob([...localParts, ...centralParts, eocd], { type: 'application/zip' });
    }

    global.SimpleZip = { createZipBlob };
})(window);
