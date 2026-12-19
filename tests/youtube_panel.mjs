// Exercise the same temporary-tab code against synthetic YouTube text responses.
import assert from 'node:assert/strict';
import { runInNewContext } from 'node:vm';
import { collect } from '../sources/youtube/session.mjs';
import { collect as visible } from '../sources/youtube/visible.mjs';

const id = 'TestVideo01';
const watch = 'https://www.youtube.com/watch?v=' + id;
const baseUrl = 'https://www.youtube.com/api/timedtext?v=' + id + '&lang=en&sig=SECRET%2Ftest';
const track = {languageCode: 'en', baseUrl};
const direct = JSON.stringify({events: [{id: 1}, {tStartMs: 1200, dDurationMs: 2000,
    segs: [{utf8: 'hello '}, {utf8: 'world'}]}]});
const cue = {transcriptSegmentRenderer: {startMs: '1200', endMs: '3200',
    snippet: {runs: [{text: 'hello '}, {text: 'world'}]}}};

function extract(html, key) {
    return JSON.parse(html)[key];
}

async function check(opts = {}) {
    const player = {playabilityStatus: opts.status || {status: 'OK'}, videoDetails: {videoId: opts.video ?? id},
        captions: {playerCaptionsTracklistRenderer: {captionTracks: opts.tracks ?? [track]}}};
    const initial = {currentVideoEndpoint: {watchEndpoint: {videoId: id}}};
    const policies = [], calls = [], location = {};
    const document = {readyState: 'complete', contentType: opts.landing ?? 'application/json',
        createElement: () => ({}), head: {appendChild: m => { m.isConnected = true; policies.push(m); }}};
    let closed = false;
    async function fetch(url, options) {
        assert.match(policies[0].content, /media-src 'none'/);
        assert.equal(options.credentials, 'same-origin');
        assert.equal(options.redirect, 'manual');
        assert.equal(options.cache, 'no-store');
        calls.push(url);
        if (calls.length === 1) {
            assert.equal(url, watch + '&hl=en');
            const html = opts.html ?? JSON.stringify({ytInitialData: initial, ytInitialPlayerResponse: player});
            return new Response(html, {headers: {'Content-Type': 'text/html'}});
        }
        assert.equal(url, baseUrl + '&fmt=json3');
        assert.equal(options.body, undefined);
        return new Response(opts.direct ?? direct, {status: opts.http ?? 200,
            headers: {'Content-Type': opts.mime || 'application/json; charset=utf-8'}});
    }
    const ctx = {document, location, fetch, TextDecoder, AbortSignal, URL};
    const page = {
        async newTab(url) {
            assert.equal(url, 'https://www.youtube.com/oembed?url=' + encodeURIComponent(watch) + '&format=json');
            location.href = url;
            return 'test-tab';
        },
        setActivePage(tab) {assert.equal(tab, 'test-tab');},
        async evaluate(js) {assert(!js.includes('fetch')); return runInNewContext(js, ctx);},
        async evaluateOnce(js) {return runInNewContext(js, ctx);},
        async closeTab(tab) {assert.equal(tab, 'test-tab'); closed = true;}
    };
    const result = await collect(page, extract, id);
    assert(closed);
    assert(!JSON.stringify(result).includes('SECRET'));
    return [JSON.parse(JSON.stringify(result)), calls.length];
}

assert.deepEqual(await check(), [{lang: 'en', track: 'uploaded', truncated: false,
    subtitles: [{text: 'hello world', start: 1.2, end: 3.2}]}, 2]);
assert.equal((await check({tracks: [{...track, kind: 'asr'}]}))[0].track, 'auto');
assert.equal((await check({direct: '{"events":[{"segs":[{"utf8":"ok"}],"tStartMs":0,"dDurationMs":1},{}]}'}))[0].truncated, true);
for (const [opts, reason, count] of [
    [{landing: 'text/html'}, 'ACCESS_RESTRICTED', 0],
    [{html: '<form action="https://consent.youtube.com/s">'}, 'ACCESS_RESTRICTED', 1],
    [{status: {status: 'LOGIN_REQUIRED', reason: 'not a bot'}}, 'CAPTCHA', 1],
    [{status: {status: 'LOGIN_REQUIRED'}}, 'NEED_LOGIN', 1],
    [{status: {status: 'UNPLAYABLE'}}, 'ACCESS_RESTRICTED', 1],
    [{video: 'TestVideo02'}, 'BAD_INPUT', 1],
    ...['&potc=1', '&exp=xpe', '&pot=SECRET'].map(suffix =>
        [{tracks: [{...track, baseUrl: baseUrl + suffix}]}, 'ACCESS_RESTRICTED', 1]),
    ...[baseUrl.replace(id, 'TestVideo02'), baseUrl.replace('www.youtube.com', 'invalid.example'),
        baseUrl.replace('/api/timedtext', '/videoplayback'), baseUrl + '&v=' + id,
        baseUrl + '&tlang=zh'].map(url => [{tracks: [{...track, baseUrl: url}]}, 'POLICY_DENIED', 1]),
    [{tracks: []}, 'NO_CONTENT', 1],
    [{tracks: [{}]}, 'TOOL_ERROR', 1],
    [{http: 429}, 'RATE_LIMITED', 2],
    [{http: 403}, 'ACCESS_RESTRICTED', 2],
    [{mime: 'video/mp4'}, 'TOOL_ERROR', 2],
    [{http: 401}, 'NEED_LOGIN', 2],
    [{direct: '{"events":[]}'}, 'NO_CONTENT', 2],
    [{direct: '{"events":[{}]}'}, 'TOOL_ERROR', 2],
    [{direct: ' '}, 'ACCESS_RESTRICTED', 2]
]) {
    const [result, n] = await check(opts);
    assert.equal(n, count);
    assert.deepEqual(result, {error: reason});
}
assert.deepEqual(await collect({}, extract, id + '&v=other'), {error: 'BAD_INPUT'});

// No networking primitives or player methods in this environment. Only the current
// matching tab may be inspected, and the borrowed lease is always released.
async function readOpen(opts = {}) {
    let attached = false, inspected = false;
    const bridge = {
        async bindTab(name) {
            assert.equal(name, 'session');
            attached = true;
            return {url: opts.bound ?? watch};
        },
        async sendCommand(action, args) {
            assert.equal(action, 'close-window');
            assert.deepEqual(args, {session: 'session', surface: 'browser'});
            attached = false;
        }
    };
    const panel = {
        getAttribute: () => 'ENGAGEMENT_PANEL_VISIBILITY_EXPANDED',
        getClientRects: () => [1],
        querySelector(selector) {
            if (selector.startsWith('ytd-transcript-segment-renderer')) return {};
            if (selector.startsWith('ytd-transcript-segment-list-renderer')) return {data: {
                initialSegments: opts.dom ? null : opts.list ?? [cue], continuations: opts.more ? [{}] : []}};
            if (selector.startsWith('ytd-transcript-footer-renderer'))
                return {textContent: 'English (auto-generated)'};
            return null;
        },
        querySelectorAll() {
            return [{getAttribute: () => opts.count, querySelector: selector =>
                ({textContent: selector.includes('timestamp') ? '1:25' : 'caption without end'})}];
        }
    };
    const document = {
        querySelector: () => ({getAttribute: () => opts.rendered ?? id}),
        querySelectorAll: () => opts.closed ? [] : [panel]
    };
    const page = {evaluateOnce(js) {
        inspected = true;
        return runInNewContext(js, {URL, document, location: {href: opts.url ?? watch}});
    }};
    const result = await visible(bridge, page, 'session', id);
    assert.equal(attached, false);
    if (opts.bound) assert.equal(inspected, false);
    return JSON.parse(JSON.stringify(result));
}

for (const opts of [{bound: watch + '&v=TestVideo02'}, {bound: watch.replace('youtube.com', 'invalid')},
    {url: watch + 'b'}, {rendered: 'TestVideo02'}]) {
    assert.equal((await readOpen(opts)).error, 'BAD_INPUT');
}
assert.equal((await readOpen({closed: true})).error, 'NO_CONTENT');
assert.deepEqual(await readOpen({list: [{transcriptSectionHeaderRenderer: {}}, cue]}),
    {subtitles: [{start: 1.2, end: 3.2, text: 'hello world'}], lang: 'en', track: 'auto', truncated: false});
assert.equal((await readOpen({more: true})).truncated, true);
assert.equal((await readOpen({list: [cue, {}]})).truncated, true);
const dom = await readOpen({dom: true});
assert.deepEqual(dom.subtitles, [{start: 85, text: 'caption without end'}]);
assert.equal(dom.truncated, true);
assert.equal((await readOpen({dom: true, count: '1'})).truncated, false);
