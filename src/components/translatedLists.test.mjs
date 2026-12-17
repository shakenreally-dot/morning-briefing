import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('a translated list renders the approved Chinese in both reader paths and preserves the source', async () => {
  const server = await createServer({server:{middlewareMode:true,hmr:false,ws:false},appType:'custom',optimizeDeps:{noDiscovery:true}});
  try {
    const { readerBlocks } = await server.ssrLoadModule('/src/utils/translatedLists.ts');
    const { OrderedBodyBlocks } = await server.ssrLoadModule('/src/components/AihotPageReader.tsx');
    const render = block => renderToStaticMarkup(createElement(OrderedBodyBlocks,{blocks:[block]}));
    const archive = JSON.parse(readFileSync('public/data/workbench/reading/2026-12-17-revision.json','utf8'));
    const clean = text => text.replace(/<[^>]+>|\s/g,'');
    const before = JSON.stringify(archive);
    let checked = 0;
    for (const id of ['82c960500bae17b2','cf141fdc12f8c7b1','472a13cd5b8ace52']) {
      const copy = archive.articles[id];
      const body = readerBlocks(copy);
      for (const [i,block] of body.entries()) {
        if (block.kind !== 'list') continue;
        const html = render(block);
        const english = render(copy.originalBodyBlocks[i]);
        for (const [n,item] of copy.bodyBlocks[i].items.entries()) {
          assert.ok(clean(html).includes(clean(item)),id+' Chinese item '+n);
          assert.ok(!clean(english).includes(clean(item)));
          checked++;
        }
        if (block.items.some(item=>item.includes('Tau-Bench 3.0 Voice'))) {
          assert.match(html,/href="https:\/\/taubench\.com\/leaderboard\?benchmark=voice"/);
        }
      }
      assert.equal(readerBlocks({...copy,translationByline:''}),copy.bodyBlocks);
    }
    assert.equal(checked,21);
    assert.equal(JSON.stringify(archive),before);

    const entry = {blocks:[{kind:'paragraph',text:'Source',inline:[{photo:{src:'./media/news/sample.jpg'}}]}]};
    const original = {kind:'list',entries:[entry],items:['Source']};
    const translated = {kind:'list',entries:[entry],items:['已翻译']};
    const copy = {translationByline:'翻译',bodyLanguage:'zh',originalBodyBlocks:[original],bodyBlocks:[translated]};
    assert.equal(readerBlocks(copy)[0].entries[0],entry);
    const edited = {blocks:[{kind:'paragraph',text:'已翻译',inline:[{tag:'b',text:'已翻译'}]}]};
    translated.entries = [edited];
    assert.equal(readerBlocks(copy)[0].entries[0],edited);
    translated.items = [];
    assert.equal(readerBlocks(copy)[0],translated);
  } finally {
    await server.close();
  }
});
