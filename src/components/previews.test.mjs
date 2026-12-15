import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, mkdir, readFile, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import sharp from 'sharp';
import { buildCardPreviews } from '../../scripts/card_previews.mjs';

test('a cover is generated once, keeps its aspect ratio and never overwrites a source', async t => {
  const root = await mkdtemp(join(tmpdir(), 'card-build-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  for (const dir of ['data/editorial', 'data/workbench', 'media/news']) {
    await mkdir(join(root, dir), { recursive: true });
  }
  const input = await sharp({ create: {
    width: 1400, height: 700, channels: 3, background: '#282828',
  } }).png({ compressionLevel: 0 }).toBuffer();
  const id = createHash('sha256').update(input).digest('hex').slice(0, 24);
  const src = './media/news/' + id + '.png';
  const data = JSON.stringify({ events: [
    { media: { src } }, { media: { src: 'https://example.org/' + src } },
    { media: { src: src.replace('news/', 'news/../') } }, {},
  ] });
  const index = join(root, 'index.html');
  await writeFile(index, '<head>\n  </head>');
  await writeFile(join(root, src), input);
  await writeFile(join(root, 'data/workbench/feature-cards.json'), data);
  await writeFile(join(root, 'data/editorial/2026-12-12.json'), data);
  const stats = await buildCardPreviews(root);
  assert.equal(stats.candidates, 1);
  assert.equal(stats.generated, 1);
  assert.ok(stats.after > 0 && stats.after < stats.before);
  assert.deepEqual(await readFile(join(root, src)), input);
  const preview = await sharp(join(root, 'media/previews', id + '.webp')).metadata();
  assert.deepEqual([preview.format, preview.width, preview.height], ['webp', 800, 400]);
  const first = await readFile(index, 'utf8');
  assert.ok(first.includes('content="' + id + '"'));
  await buildCardPreviews(root);
  assert.equal(await readFile(index, 'utf8'), first);
  await writeFile(join(root, src), 'unavailable');
  assert.equal((await buildCardPreviews(root)).generated, 0);
  assert.ok(!(await readFile(index, 'utf8')).includes(id));
});
