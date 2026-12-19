// No browser or network. Run the actual tab expressions against synthetic responses.
import assert from 'node:assert/strict';
import { runInNewContext } from 'node:vm';
import { collect } from '../sources/bilibili/captions.mjs';

const bv = 'BV1Te5tVide0';
const api = 'https://api.bilibili.com';
const url = api + '/x/web-interface/view?bvid=' + bv;
const good = {lan: 'ai-zh', ai_type: 1, subtitle_url: '//aisubtitle.hdslb.com/bfs/ai_subtitle/prod/example?fake=SECRET'};

async function run(tracks, login = false, opts = {}) {
    const calls = [], policies = [];
    const view = {code: 0, data: {bvid: bv, pages: [{page: 2, cid: 42}]}};
    const document = {readyState: 'complete', contentType: 'application/json',
        querySelector: () => ({textContent: JSON.stringify(view)}),
        createElement: () => ({}), head: {
            appendChild: m => { m.isConnected = true; policies.push(m); },
            querySelectorAll: () => policies
        }};
    async function fetch(address, options) {
        assert.equal(options.redirect, 'error');
        assert.match(policies[0].content, /media-src 'none'/);
        calls.push(address);
        let data;
        if (calls.length === 1) {
            assert.equal(address, api + '/x/web-interface/nav');
            data = {code: 0, data: {isLogin: !opts.loggedOut, wbi_img: {img_url: 'a', sub_url: 'b'}}};
        } else if (calls.length === 2) {
            assert.equal(address, api + '/x/player/wbi/v2?bvid=' + bv + '&cid=42&w_rid=test');
            data = {code: opts.code || 0, data: {cid: opts.cid || 42, need_login_subtitle: login,
                subtitle: {subtitles: tracks}}};
        } else {
            assert.equal(address, 'https:' + tracks[0].subtitle_url);
            assert.equal(options.credentials, 'omit');
            data = {body: opts.rows ?? [{from: 0, to: 2, content: '测试'}]};
        }
        return new Response(JSON.stringify(data), {status: calls.length === 3 ? opts.status || 200 : 200,
            headers: {'Content-Type': calls.length === 3 && opts.mime || 'application/json'}});
    }
    const ctx = {location: {href: url}, document, fetch, AbortSignal, TextDecoder, URL, URLSearchParams};
    let closed = false;
    const page = {
        async newTab(target) {assert.equal(target, url); return 'mock';},
        setActivePage(id) {assert.equal(id, 'mock');},
        async evaluate(js) {assert(!js.includes('fetch')); return runInNewContext(js, ctx);},
        async evaluateOnce(js) {return runInNewContext(js, ctx);},
        async closeTab(id) {assert.equal(id, 'mock'); closed = true;}
    };
    const result = await collect(page, async (_, p) => ({...p, w_rid: 'test'}), bv, 2);
    assert(closed);
    assert(!JSON.stringify(result).includes('SECRET'));
    return [result, calls.length];
}

const [success, count] = await run([good], true);
assert.equal(count, 3);
assert.equal(success.track, 'auto');
assert.equal(success.subtitles[0].text, '测试');
const uploaded = {lan: 'zh-CN', ai_type: 0, subtitle_url: '//i0.hdslb.com/bfs/subtitle/example.json'};
assert.equal((await run([uploaded]))[0].track, 'uploaded');
for (const [tracks, login, opts, reason, n] of [
    [[], true, {}, 'NEED_LOGIN', 2], [[], false, {}, 'NO_CONTENT', 2],
    [[good], false, {loggedOut: true}, 'NEED_LOGIN', 1],
    [[good], false, {code: -352}, 'CAPTCHA', 2],
    [[good], false, {code: -412}, 'ACCESS_RESTRICTED', 2],
    [undefined, false, {}, 'TOOL_ERROR', 2],
    [[good], false, {cid: 43}, 'TOOL_ERROR', 2],
    [[{...good, subtitle_url: ''}], false, {}, 'ACCESS_RESTRICTED', 2],
    [[{...good, subtitle_url: 'https://bad.invalid/x.json'}], false, {}, 'POLICY_DENIED', 2],
    [[{...good, subtitle_url: '//i0.hdslb.com/media.mp4'}], false, {}, 'POLICY_DENIED', 2],
    [[good], false, {status: 429}, 'RATE_LIMITED', 3],
    [[good], false, {rows: []}, 'NO_CONTENT', 3],
    [[good], false, {rows: [{from: 5, to: 2, content: '时间倒置'}]}, 'TOOL_ERROR', 3],
    [[good], false, {mime: 'video/mp4'}, 'TOOL_ERROR', 3]
]) {
    const [result, calls] = await run(tracks, login, opts);
    assert.equal(result.error, reason);
    assert.equal(calls, n);
}
