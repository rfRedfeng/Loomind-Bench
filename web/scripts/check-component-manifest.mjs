import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const readJson = async (name) => JSON.parse(await readFile(path.resolve(here, name), 'utf8'));
const [source, compatibility] = await Promise.all([
  readJson('../../loomind_bench/page_system/component-manifest.json'),
  readJson('../src/page-system/standard.manifest.json'),
]);

if (JSON.stringify(source) !== JSON.stringify(compatibility)) {
  throw new Error('standard.manifest.json is stale; copy the package component manifest before building');
}

const componentSource = await readFile(path.resolve(here, '../src/page-system/standard.tsx'), 'utf8');
const views = componentSource.match(/const views\s*=\s*\{([^}]*)\}/s)?.[1];
if (!views) throw new Error('could not read standard renderer map');
const rendererIds = [...views.matchAll(/(?:^|,)\s*([A-Za-z][A-Za-z0-9_-]*)\s*(?=,|$)/gm)]
  .map((match) => match[1]).sort();
const manifestIds = source.components.map((entry) => entry.id).sort();
if (new Set(manifestIds).size !== manifestIds.length) throw new Error('duplicate standard component id');
if (JSON.stringify(rendererIds) !== JSON.stringify(manifestIds)) {
  throw new Error(`renderer/manifest mismatch: renderers=${rendererIds.join(',')} manifest=${manifestIds.join(',')}`);
}

for (const entry of source.components) {
  const min = entry.minSize;
  const size = entry.defaultSize;
  const max = entry.maxSize;
  if (!min || !size || !max || min.some((n, i) => n > size[i]) || max.some((n, i) => n != null && size[i] > n)) {
    throw new Error(`invalid dimensions for ${entry.id}`);
  }
}
