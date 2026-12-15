/** Build disposable list thumbnails. Publisher images and article JSON are immutable. */
import { createHash } from 'node:crypto';
import { lstat, mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import sharp from 'sharp';

const source = /^\.\/media\/((?:news\/)?([a-z0-9_-]{1,100})\.(?:jpg|jpeg|png|webp))$/;
const marker = /[ \t]*<meta name="news-card-previews" content="[a-z0-9_./~= -]*" \/>\n?/g;

export async function buildCardPreviews(root) {
  const path = name => join(root, name);
  const index = path('index.html');
  const html = (await readFile(index, 'utf8')).replace(marker, '');
  if (!html.includes('</head>')) throw new Error('首页缺少可写入封面索引的 head');
  const editions = (await readdir(path('data/editorial')))
    .filter(name => /^\d{4}-\d{2}-\d{2}\.json$/.test(name)).sort().slice(-7);
  const candidates = new Map();
  for (const name of ['workbench/feature-cards.json', ...editions.map(day => 'editorial/' + day)]) {
    const { events } = JSON.parse(await readFile(path('data/' + name), 'utf8'));
    for (const { media } of events ?? []) {
      const match = typeof media?.src === 'string' && source.exec(media.src);
      if (match && media.editorialValue?.placement !== 'omit') candidates.set(match[1], match[2]);
    }
  }

  await mkdir(path('media/previews'), { recursive: true });
  const ready = [];
  let before = 0, after = 0;
  // Process one source at a time so a large edition cannot exhaust a small runner.
  for (const [name, stem] of candidates) {
    const src = 'media/' + name;
    try {
      const file = await lstat(path(src));
      if (!file.isFile() || file.size < 20_000 || file.size > 20_000_000) continue;
      const raw = await readFile(path(src));
      const id = createHash('sha256').update(raw).digest('hex').slice(0, 24);
      if (/^[a-f0-9]{24}$/.test(stem) && stem !== id) {
        throw new Error('原图与文件名校验不符');
      }
      const image = sharp(raw, { limitInputPixels: 45_000_000 });
      const { pages, format } = await image.metadata();
      if (pages > 1 || !['jpeg', 'png', 'webp'].includes(format)) continue;
      const result = await image.autoOrient()
        .resize({ width: 800, height: 720, fit: 'inside', withoutEnlargement: true })
        .webp({ quality: 84, effort: 4 }).toBuffer();
      if (result.length > raw.length * 0.88) continue;
      const output = path('media/previews/' + id + '.webp');
      await writeFile(output, result);
      ready.push(stem === id && name.startsWith('news/') ? id : name + '~' + id);
      before += raw.length;
      after += result.length;
    } catch (error) {
      console.warn('列表保留原图', name, error.message);
    }
  }
  // Legacy filenames map to immutable hashes too. No extra manifest request.
  const meta = '<meta name="news-card-previews" content="' + ready.sort().join(' ') + '" />\n  ';
  await writeFile(index, html.replace('</head>', meta + '</head>'));
  return { candidates: candidates.size, generated: ready.length, before, after };
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  console.log('封面缩略图', await buildCardPreviews(resolve('dist')));
}
