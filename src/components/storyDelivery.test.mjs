import assert from 'node:assert/strict';
import test from 'node:test';
import { createServer } from 'vite';

test('direct newspaper reading uses one file, checks identity and has a legacy recovery path', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', optimizeDeps: { noDiscovery: true },
  });
  const original = globalThis.fetch;
  try {
    const { readStoryReading, individualReaderId, readUpdates, readResearchSnapshot, readEdition,
      editionReaderState, sameRecentRelease, readPublishedRevision } = await server.ssrLoadModule('/src/utils/reading.ts');
    const date = '2026-12-14';
    const id = '0123456789abcdef';
    const sourceUrl = 'https://example.org/article';
    const story = { id, authority: { url: sourceUrl }, useEditionReader: true };
    const article = { sourceUrl, fullTextStatus: 'complete', bodyBlocks: [{ kind: 'paragraph', text: '文末' }] };
    const valid = { date, articles: { [id]: article } };
    assert.equal(individualReaderId(story), id);
    assert.equal(individualReaderId({ ...story, id:'../untrusted' }), undefined);
    let files = [];
    globalThis.fetch = async url => { files.push(url); return Response.json(valid); };
    const read = () => readStoryReading(date, id, sourceUrl);
    assert.deepEqual(await read(), valid);
    assert.equal(files.length, 1);
    assert.ok(files[0].includes('/story-readers/' + date + '/' + id + '.json'));
    for (const wrong of [null, { ...valid, date:'2026-12-13' }, { date, articles:{ other:article } },
      ...[{ sourceUrl:'https://example.org/wrong' }, { bodyBlocks:[] }, { sourceLinkOnly:true },
        { readerWithdrawn: true }, { fullTextStatus:'unavailable' }].map(change => ({ date, articles:{ [id]: { ...article, ...change } } }))]) {
      files = [];
      globalThis.fetch = async url => {
        files.push(url);
        if (url.includes('/story-readers/')) return wrong ? Response.json(wrong) : new Response('',{status:404});
        return Response.json(url.includes('-revision.json') ? valid : { date, articles:{} });
      };
      assert.deepEqual(await read(),valid);
      assert.equal(files.length,3);
    }
    globalThis.fetch = async () => { throw new TypeError('unreachable'); };
    assert.equal(editionReaderState(story,await read()),'missing');
    // A retry works without changing the URL or marking the missing body as read.
    globalThis.fetch = async () => Response.json(valid);
    assert.equal(editionReaderState(story,await read()),'ready');
    files = [];
    globalThis.fetch = async url => {
      files.push(url);
      return Response.json({ date, id:date, storyCount:0, events:[], photos:[] });
    };
    await Promise.all([readEdition(date),readResearchSnapshot(date),readUpdates(date)]);
    assert.equal(files.filter(url => url.includes('photos.json')).length,1);
    const version = 'abcde'.repeat(8);
    const checked = { version, time: 1000 };
    assert.equal(sameRecentRelease(checked, version, 121000), true);
    for (const [v,time] of [[null,121000],['abcde',121000],[version,901],[version,601000]]) {
      assert.equal(sameRecentRelease(checked,v,time),false);
    }
    for (const marker of [version + '\n','<html>404</html>','Bad Gateway']) {
      globalThis.fetch = async () => new Response(marker);
      assert.equal(await readPublishedRevision(),marker.startsWith('abc') ? version : null);
    }
  } finally {
    globalThis.fetch = original;
    await server.close();
  }
});
