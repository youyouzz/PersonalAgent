// Open only a JSON document in a dedicated tab. Treat watch HTML as inert text.
// The browser supplies same-origin credentials. No cookie or signed URL leaves the tab.
import { randomUUID } from 'node:crypto';
import { pathToFileURL } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

async function readCaptions(videoId, landing, extract) {
    const origin = 'https://www.youtube.com';
    const failure = error => ({error});
    class Stop extends Error {}
    const codes = {401: 'NEED_LOGIN', 403: 'ACCESS_RESTRICTED', 404: 'NOT_FOUND', 429: 'RATE_LIMITED'};

    async function read(path, caption = false) {
        const response = await fetch(origin + path, {
            credentials: 'same-origin', redirect: 'manual', cache: 'no-store', referrerPolicy: 'no-referrer',
            signal: AbortSignal.timeout(12000)
        });
        const mime = response.headers.get('content-type')?.split(';')[0].trim().toLowerCase();
        const accepted = caption ? ['application/json', 'text/plain', 'text/xml', 'application/xml'] : ['text/html'];
        if (response.status !== 200 || !accepted.includes(mime)) {
            await response.body?.cancel();
            const wall = response.type === 'opaqueredirect' || mime === 'text/html' ||
                (response.status >= 300 && response.status < 400);
            throw new Stop(codes[response.status] || (wall ? 'ACCESS_RESTRICTED' : 'TOOL_ERROR'));
        }
        const reader = response.body.getReader(), decoder = new TextDecoder();
        let size = 0, text = '';
        for (;;) {
            const {value, done} = await reader.read();
            if (done) return text + decoder.decode();
            if ((size += value.length) > 4_000_000) {
                await reader.cancel();
                throw new Stop('TOOL_ERROR');
            }
            text += decoder.decode(value, {stream: true});
        }
    }

    async function readTrack(track) {
        const url = new URL(track.baseUrl, origin);
        const q = url.searchParams;
        if (url.origin !== origin || url.username || url.password || url.hash ||
            url.pathname !== '/api/timedtext' || q.getAll('v').length !== 1 || q.get('v') !== videoId ||
            q.getAll('lang').length !== 1 || q.get('lang') !== track.languageCode || q.has('tlang'))
            return failure('POLICY_DENIED');
        if (q.getAll('exp').some(v => v.split(',').includes('xpe')) || q.has('pot') || q.has('potc')) {
            return failure('ACCESS_RESTRICTED');
        }
        // Preserve the signed query exactly. Only request a text format when none is specified.
        const path = url.pathname + url.search + (q.has('fmt') ? '' : '&fmt=json3');
        const raw = await read(path, true);
        if (!raw.trim()) return failure('ACCESS_RESTRICTED');
        const subtitles = [];
        let truncated = false;
        function add(start, duration, text) {
            if (!Number.isFinite(start) || !Number.isFinite(duration) || start < 0 || duration < 0 ||
                typeof text !== 'string' || !text.trim()) {
                truncated = true;
                return;
            }
            subtitles.push({start: start / 1000, end: (start + duration) / 1000, text});
        }
        if (raw.trimStart().startsWith('<')) {
            if (/<!DOCTYPE/i.test(raw)) return failure('TOOL_ERROR');
            const doc = new DOMParser().parseFromString(raw, 'application/xml');
            if (!['timedtext', 'transcript'].includes(doc.documentElement.nodeName) ||
                doc.querySelector('parsererror')) return failure('TOOL_ERROR');
            for (const cue of doc.querySelectorAll('body > p, transcript > text')) {
                const ms = cue.nodeName === 'p';
                const start = cue.getAttribute(ms ? 't' : 'start'), duration = cue.getAttribute(ms ? 'd' : 'dur');
                add(parseFloat(start) * (ms ? 1 : 1000), parseFloat(duration) * (ms ? 1 : 1000), cue.textContent);
            }
        } else {
            const data = JSON.parse(raw);
            if (!Array.isArray(data.events)) return failure(codes[data.error?.code] || 'TOOL_ERROR');
            for (const event of data.events) {
                if (event.segs === undefined && event.id !== undefined) continue; // Window definition
                if (!Array.isArray(event.segs) || event.segs.some(s => typeof s?.utf8 !== 'string')) {
                    truncated = true;
                    continue;
                }
                const text = event.segs.map(s => s.utf8).join('');
                if (text.trim()) add(event.tStartMs, event.dDurationMs, text);
            }
        }
        if (!subtitles.length) return failure(truncated ? 'TOOL_ERROR' : 'NO_CONTENT');
        return {lang: track.languageCode, track: track.kind === 'asr' ? 'auto' : 'uploaded', subtitles, truncated};
    }

    try {
        if (location.href !== landing || document.contentType !== 'application/json')
            return failure('ACCESS_RESTRICTED');
        const meta = document.createElement('meta');
        meta.httpEquiv = 'Content-Security-Policy';
        meta.content = "default-src 'none'; media-src 'none'; connect-src " + origin + '/watch ' +
            origin + '/api/timedtext';
        document.head.appendChild(meta);
        if (!meta.isConnected) return failure('POLICY_DENIED');

        const html = await read('/watch?v=' + videoId + '&hl=en');
        if (html.includes('class="g-recaptcha"')) return failure('CAPTCHA');
        if (html.includes('action="https://consent.youtube.com/')) return failure('ACCESS_RESTRICTED');
        const player = extract(html, 'ytInitialPlayerResponse');
        const status = player?.playabilityStatus;
        if (status?.status === 'LOGIN_REQUIRED')
            return failure(/bot|captcha/i.test(status.reason) ? 'CAPTCHA' : 'NEED_LOGIN');
        if (status?.status === 'ERROR' && status.reason === 'Video unavailable') return failure('NOT_FOUND');
        if (!status?.status) return failure('TOOL_ERROR');
        if (status.status !== 'OK') return failure('ACCESS_RESTRICTED');
        const initial = extract(html, 'ytInitialData');
        const watchId = initial?.currentVideoEndpoint?.watchEndpoint?.videoId;
        if (player.videoDetails?.videoId !== videoId || (watchId && watchId !== videoId))
            return failure('BAD_INPUT');

        const tracks = player.captions?.playerCaptionsTracklistRenderer?.captionTracks ?? [];
        const languages = ['zh-Hans', 'zh-CN', 'zh', 'zh-Hant', 'en'];
        if (!Array.isArray(tracks)) return failure('TOOL_ERROR');
        if (!tracks.length) return failure('NO_CONTENT');
        const preferred = rows => languages.map(lang => rows.find(t => t.languageCode === lang)).find(Boolean);
        const track = preferred(tracks.filter(t => t.kind !== 'asr')) || preferred(tracks) || tracks[0];
        if (!track?.baseUrl || typeof track.baseUrl !== 'string') return failure('TOOL_ERROR');
        return await readTrack(track);
    } catch (error) {
        if (error instanceof Stop) return failure(error.message);
        return failure(error.name === 'TimeoutError' ? 'TIMEOUT' : 'TOOL_ERROR');
    }
}

export async function collect(page, extract, videoId) {
    if (!/^[\w-]{11}$/.test(videoId)) return {error: 'BAD_INPUT'};
    const target = 'https://www.youtube.com/watch?v=' + videoId;
    const landing = 'https://www.youtube.com/oembed?url=' + encodeURIComponent(target) + '&format=json';
    const tab = await page.newTab(landing);
    if (!tab) return {error: 'TOOL_UNAVAILABLE'};
    try {
        page.setActivePage(tab);
        for (let i = 0; i < 50; i++) {
            await delay(150);
            if (await page.evaluate("location.href !== 'about:blank' && document.readyState === 'complete'")) {
                return await page.evaluateOnce('(' + readCaptions.toString() + ')(' +
                    JSON.stringify(videoId) + ',' + JSON.stringify(landing) + ',' + extract.toString() + ')');
            }
        }
        return {error: 'TIMEOUT'};
    } finally {
        await page.closeTab(tab);
    }
}

async function main(root, videoId) {
    const {getDaemonHealth} = await import(pathToFileURL(root + '/dist/src/browser/daemon-transport.js'));
    if ((await getDaemonHealth()).state !== 'ready') return {error: 'TOOL_UNAVAILABLE'};
    const {Page} = await import(pathToFileURL(root + '/dist/src/browser/page.js'));
    const {extractJsonAssignmentFromHtml} = await import(pathToFileURL(root + '/clis/youtube/utils.js'));
    const page = new Page('yt-text-' + randomUUID(), 60, undefined, 'background');
    try {
        return await collect(page, extractJsonAssignmentFromHtml, videoId);
    } finally {
        await page.closeWindow();
    }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    const result = await main(...process.argv.slice(2)).catch(e => ({
        error: /extension not connected|bridge.*unavailable/i.test(e.message) ? 'TOOL_UNAVAILABLE' : 'TOOL_ERROR'
    }));
    process.stdout.write(JSON.stringify(result));
}
