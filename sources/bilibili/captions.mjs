// Use the installed OpenCLI bridge and its Bilibili signer, without site pre-navigation.
// Only the requested video's JSON document is opened. Signed caption URLs stay in the tab.
import { randomUUID } from 'node:crypto';
import { pathToFileURL } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

const hosts = ['aisubtitle.hdslb.com', 'subtitle.hdslb.com', 'i0.hdslb.com',
    'i1.hdslb.com', 'i2.hdslb.com', 'subtitle.bilibili.com', 'aisubtitle.bilibili.com'];

// This self-contained function runs in a temporary metadata tab, once per step.
async function readText(bvid, part, cdns, signed) {
    const api = 'https://api.bilibili.com';
    const error = code => ({error: code});
    class ResponseError extends Error {}
    const codes = {'-101': 'NEED_LOGIN', '-352': 'CAPTCHA', '-412': 'ACCESS_RESTRICTED',
        '-403': 'ACCESS_RESTRICTED', '-404': 'NOT_FOUND', '-509': 'RATE_LIMITED'};
    async function json(url, caption = false) {
        const response = await fetch(url, {credentials: caption ? 'omit' : 'same-origin',
            cache: 'no-store', redirect: 'error', referrerPolicy: 'origin',
            signal: AbortSignal.timeout(12000), headers: {Accept: 'application/json, text/plain'}});
        const mime = response.headers.get('content-type')?.split(';')[0].trim().toLowerCase();
        if (!response.ok || !['application/json', 'text/json', 'text/plain'].includes(mime)) {
            await response.body?.cancel();
            const reason = {401: 'NEED_LOGIN', 403: 'ACCESS_RESTRICTED', 412: 'ACCESS_RESTRICTED',
                429: 'RATE_LIMITED', 404: 'NOT_FOUND'}[response.status];
            throw new ResponseError(reason || (mime === 'text/html' ? 'ACCESS_RESTRICTED' : 'TOOL_ERROR'));
        }
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let text = '', bytes = 0;
        for (;;) {
            const {done, value} = await reader.read();
            if (done) break;
            if ((bytes += value.length) > 4_000_000) {
                await reader.cancel();
                throw new ResponseError('TOOL_ERROR');
            }
            text += decoder.decode(value, {stream: true});
        }
        return JSON.parse(text + decoder.decode());
    }

    try {
        if (location.href !== api + '/x/web-interface/view?bvid=' + bvid ||
            document.contentType !== 'application/json') return error('ACCESS_RESTRICTED');
        const view = JSON.parse(document.querySelector('pre').textContent);
        if (view.code !== 0) return error(codes[view.code] || 'TOOL_ERROR');
        const pages = view.data.pages.filter(p => p.page === part);
        if (view.data.bvid !== bvid || pages.length !== 1 ||
            !Number.isSafeInteger(pages[0].cid) || pages[0].cid <= 0) return error('BAD_INPUT');
        const cid = pages[0].cid;
        const policy = "default-src 'none'; media-src 'none'; connect-src " +
            [api + '/x/web-interface/nav', api + '/x/player/wbi/v2',
                ...cdns.map(host => 'https://' + host)].join(' ');
        if (!signed) {
            const meta = document.createElement('meta');
            meta.httpEquiv = 'Content-Security-Policy';
            meta.content = policy;
            document.head.appendChild(meta);
            if (!meta.isConnected) return error('POLICY_DENIED');
            const nav = await json(api + '/x/web-interface/nav');
            if (nav.code !== 0) return error(codes[nav.code] || 'TOOL_ERROR');
            if (nav.data.isLogin === false) return error('NEED_LOGIN');
            if (nav.data.isLogin !== true) return error('TOOL_ERROR');
            const {img_url, sub_url} = nav.data.wbi_img;
            if (!img_url || !sub_url) return error('TOOL_ERROR');
            return {cid, wbi_img: {img_url, sub_url}};
        }
        if (![...document.head.querySelectorAll('meta')].some(m =>
            m.httpEquiv === 'Content-Security-Policy' && m.content === policy) ||
            signed.bvid !== bvid || String(signed.cid) !== String(cid)) return error('POLICY_DENIED');
        const info = await json(api + '/x/player/wbi/v2?' + new URLSearchParams(signed));
        if (info.code !== 0) return error(codes[info.code] || 'TOOL_ERROR');
        const data = info.data;
        if ((data.bvid && data.bvid !== bvid) || (data.cid && Number(data.cid) !== cid))
            return error('TOOL_ERROR');
        const tracks = data.subtitle?.subtitles;
        if (!Array.isArray(tracks)) return error('TOOL_ERROR');
        // As in OpenCLI's bilibili/subtitle, the login hint only explains an empty list.
        if (!tracks.length) return error(data.need_login_subtitle === true ? 'NEED_LOGIN' : 'NO_CONTENT');
        const selected = tracks[0];
        if (typeof selected?.subtitle_url !== 'string') return error('TOOL_ERROR');
        if (!selected.subtitle_url.trim()) return error('ACCESS_RESTRICTED');
        const url = new URL(selected.subtitle_url, api);
        const captionPath = /^\/bfs\/(?:ai_subtitle|subtitle)\/(?:[\w-]+\/)*[\w-]+(?:\.json)?$/;
        if (url.protocol !== 'https:' || url.username || url.password || url.port ||
            !cdns.includes(url.hostname) || !captionPath.test(url.pathname)) {
            return error('POLICY_DENIED');
        }
        const body = await json(url.href, true);
        const rows = Array.isArray(body) ? body : body.body;
        if (!Array.isArray(rows)) return error('TOOL_ERROR');
        if (!rows.length) return error('NO_CONTENT');
        const lang = selected.lan;
        const track = /^ai-/i.test(lang) || selected.ai_type > 0 ? 'auto' :
            selected.ai_type === 0 ? 'uploaded' : 'unknown';
        if (rows.some(r => !Number.isFinite(r.from) || !Number.isFinite(r.to) ||
            r.from < 0 || r.to < r.from || typeof r.content !== 'string')) return error('TOOL_ERROR');
        return {track, lang, subtitles: rows.map(r => ({start: r.from, end: r.to, text: r.content}))};
    } catch (e) {
        if (e instanceof ResponseError) return error(e.message);
        return error(e.name === 'TimeoutError' ? 'TIMEOUT' : 'TOOL_ERROR');
    }
}

export async function collect(page, sign, bvid, part) {
    if (!/^BV[0-9a-zA-Z]{10}$/.test(bvid) || !Number.isInteger(part) || part < 1 || part > 9999)
        return {error: 'BAD_INPUT'};
    const url = 'https://api.bilibili.com/x/web-interface/view?bvid=' + bvid;
    const run = signed => page.evaluateOnce('(' + readText.toString() + ')(...' +
        JSON.stringify([bvid, part, hosts, signed]) + ')');
    const tab = await page.newTab(url);
    if (!tab) return {error: 'TOOL_UNAVAILABLE'};
    try {
        page.setActivePage(tab);
        // Only this local readiness check may be retried by the bridge during navigation.
        for (let i = 0; i < 50; i++) {
            await delay(150);
            if (await page.evaluate(`location.href !== 'about:blank' && document.readyState === 'complete' &&
                (document.contentType !== 'application/json' || !!document.querySelector('pre')?.textContent)`)) {
                const meta = await run(null);
                if (meta.error) return meta;
                // Supply only public image URLs to the bundled signer, no account fields.
                const signed = await sign({evaluate: async () => ({data: {wbi_img: meta.wbi_img}})},
                    {bvid, cid: meta.cid});
                return await run(signed);
            }
        }
        return {error: 'TIMEOUT'};
    } finally {
        await page.closeTab(tab);
    }
}

async function main(root, bvid, part) {
    const {Page} = await import(pathToFileURL(root + '/dist/src/browser/page.js'));
    const {wbiSign} = await import(pathToFileURL(root + '/clis/bilibili/utils.js'));
    const page = new Page('bili-text-' + randomUUID(), 60, undefined, 'background');
    try {
        return await collect(page, wbiSign, bvid, Number(part));
    } finally {
        await page.closeWindow();
    }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    const result = await main(...process.argv.slice(2)).catch(() => ({error: 'TOOL_ERROR'}));
    process.stdout.write(JSON.stringify(result));
}
