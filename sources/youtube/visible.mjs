// Explicit, local-only mode. Never navigate, click, scroll, or read the player.
import { randomUUID } from 'node:crypto';
import { pathToFileURL } from 'node:url';

function matches(url, id) {
    try {
        const u = new URL(url);
        const videos = u.searchParams.getAll('v');
        return u.origin === 'https://www.youtube.com' && u.pathname === '/watch' &&
            videos.length === 1 && videos[0] === id;
    } catch { return false; }
}

function readVisible(videoId, matches) {
    if (!matches(location.href, videoId)) return {error: 'BAD_INPUT'};
    const active = document.querySelector('ytd-watch-flexy[video-id]:not([hidden])');
    if (active && active.getAttribute('video-id') !== videoId) return {error: 'BAD_INPUT'};
    const panels = [...document.querySelectorAll('ytd-engagement-panel-section-list-renderer')]
        .filter(el => el.getAttribute('visibility') === 'ENGAGEMENT_PANEL_VISIBILITY_EXPANDED' &&
            el.getClientRects().length && el.querySelector('ytd-transcript-segment-renderer, transcript-segment-view-model'));
    if (panels.length !== 1) return {error: panels.length ? 'BAD_INPUT' : 'NO_CONTENT'};
    const panel = panels[0];
    const list = panel.querySelector('ytd-transcript-segment-list-renderer')?.data;
    const segments = list?.initialSegments;
    const subtitles = [];
    let truncated = Boolean(list?.continuations?.length || panel.querySelector(
        'ytd-continuation-item-renderer:not([hidden]), [aria-busy="true"]') ||
        panel.querySelector('input[type="search"], ytd-transcript-search-panel-renderer input')?.value?.trim());
    if (Array.isArray(segments) && segments.length) {
        // Use only the rendered transcript component's own rows, never page-wide JSON.
        for (const row of segments) {
            if (row.transcriptSectionHeaderRenderer) continue;
            const cue = row.transcriptSegmentRenderer;
            const text = cue?.snippet?.simpleText ?? cue?.snippet?.runs?.map(r => r.text).join('');
            if (!text?.trim() || !/^\d+$/.test(cue.startMs) || !/^\d+$/.test(cue.endMs) ||
                Number(cue.endMs) < Number(cue.startMs)) {
                truncated = true;
                continue;
            }
            subtitles.push({start: Number(cue.startMs) / 1000, end: Number(cue.endMs) / 1000, text});
        }
    } else {
        const rows = panel.querySelectorAll('ytd-transcript-segment-renderer, transcript-segment-view-model');
        for (const row of rows) {
            const time = row.querySelector('.segment-timestamp, .ytwTranscriptSegmentViewModelTimestamp')
                ?.textContent.trim();
            const text = row.querySelector('.segment-text, span[role="text"], .ytAttributedStringHost')
                ?.textContent.trim();
            if (!text) { truncated = true; continue; }
            const start = /^\d+(?::[0-5]\d){1,2}$/.test(time)
                ? time.split(':').reduce((a, b) => a * 60 + Number(b), 0) : undefined;
            subtitles.push({start, text});
        }
        // A virtualized or filtered DOM may expose only a slice of the selected track.
        const count = Number(rows[0]?.getAttribute('aria-setsize'));
        if (!count || count !== rows.length) truncated = true;
    }
    if (!subtitles.length) return {error: 'NO_CONTENT'};
    const selected = panel.querySelector('ytd-transcript-footer-renderer [aria-selected="true"], ' +
        'ytd-transcript-footer-renderer #label, yt-chip-cloud-chip-renderer[aria-selected="true"]')
        ?.textContent?.trim() || '';
    const track = /auto-generated|自动生成|自動產生/i.test(selected) ? 'auto' : 'unknown';
    const lang = /^(English|英语|英語)/i.test(selected) ? 'en' : /^(Chinese|中文)/i.test(selected) ? 'zh' : undefined;
    return {track, lang, subtitles, truncated};
}

export async function collect(bridge, page, session, videoId) {
    if (!/^[\w-]{11}$/.test(videoId)) return {error: 'BAD_INPUT'};
    const bound = await bridge.bindTab(session);
    try {
        if (!matches(bound?.url, videoId)) return {error: 'BAD_INPUT'};
        return await page.evaluateOnce('(' + readVisible.toString() + ')(' +
            JSON.stringify(videoId) + ',' + matches.toString() + ')');
    } finally {
        // OpenCLI's unbind command only detaches this lease, leaving the user's tab intact.
        await bridge.sendCommand('close-window', {session, surface: 'browser'});
    }
}

async function main(root, videoId) {
    const bridge = await import(pathToFileURL(root + '/dist/src/browser/daemon-client.js'));
    if ((await bridge.getDaemonHealth()).state !== 'ready') return {error: 'TOOL_UNAVAILABLE'};
    const {Page} = await import(pathToFileURL(root + '/dist/src/browser/page.js'));
    const session = 'yt-panel-' + randomUUID();
    return collect(bridge, new Page(session, 60), session, videoId);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    const result = await main(...process.argv.slice(2)).catch(() => ({error: 'TOOL_ERROR'}));
    process.stdout.write(JSON.stringify(result));
}
