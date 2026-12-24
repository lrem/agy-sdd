/**
 * Unit tests for skill page filenames and quick-reference tile generation.
 *
 * In `agy-sdd`, every skill carries the `sdd-` prefix (e.g., `sdd-index`), so
 * no generated skill page collides with the reserved `skills/index.mdx`
 * hero-tile overview file. These tests verify that invariant as well as
 * `generate-commands.js`'s Antigravity-native `<CommandTile>` output.
 *
 * Run with `node --test`:
 *
 *   node --test docs-site/scripts/__tests__/skill-index-collision.test.js
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const REPO_ROOT = path.resolve(__dirname, '../../..');
const TRANSFORM = path.join(REPO_ROOT, 'docs-site/scripts/transform-skills.js');
const SIDEBARS = path.join(REPO_ROOT, 'docs-site/sidebars.ts');
const MANIFEST = path.join(REPO_ROOT, 'skills/_index.json');
const GENERATE_COMMANDS = path.join(REPO_ROOT, 'docs-site/scripts/generate-commands.js');

test('every manifest skill is sdd-prefixed and avoids the reserved index filename', () => {
  const manifest = JSON.parse(fs.readFileSync(MANIFEST, 'utf-8'));
  const names = Object.values(manifest).flat();
  assert.ok(names.includes('sdd-index'), 'expected sdd-index in skills/_index.json');
  assert.ok(!names.includes('index'), 'bare index would collide with skills/index.mdx');
  for (const name of names) {
    assert.match(name, /^sdd-[a-z0-9-]+$/, `skill "${name}" must carry the sdd- prefix`);
  }
});

test('transform-skills.js retains pageFileBase() and pageSlug() guards', () => {
  const src = fs.readFileSync(TRANSFORM, 'utf-8');
  assert.match(src, /function pageFileBase\(name\)/);
  assert.match(src, /function pageSlug\(name\)/);
  assert.match(src, /const destPath = path\.join\(SKILLS_DEST, `\$\{pageFileBase\(name\)\}\.mdx`\)/);
  assert.match(src, /JSON\.stringify\(pageSlug\(name\)\)/);
});

test('generate-commands.js emits Antigravity-native sdd-* tiles without /sdd: prefixes', () => {
  const { renderQuickReference, applyRouteOverrides } = require(GENERATE_COMMANDS);
  const manifest = JSON.parse(fs.readFileSync(MANIFEST, 'utf-8'));
  const mdx = renderQuickReference(manifest, path.join(REPO_ROOT, 'skills'));
  assert.match(mdx, /<CommandTile name=\{"sdd-index"\}/);
  assert.match(mdx, /href=\{"\/skills\/sdd-index"\}/);
  assert.doesNotMatch(mdx, /\/sdd:/);
  assert.equal(
    applyRouteOverrides(' href={"/skills/index"}'),
    ' href={"/skills/index-skill"}',
  );
});

test('sidebars.ts keeps the hero-tile overview at skills/index', () => {
  const src = fs.readFileSync(SIDEBARS, 'utf-8');
  assert.match(src, /id: 'skills\/index', label: 'Overview'/);
});

test('every manifest skill has a generated page when docs-generated exists', () => {
  const generated = path.join(REPO_ROOT, 'docs-generated/skills');
  if (!fs.existsSync(generated)) {
    return;
  }
  const manifest = JSON.parse(fs.readFileSync(MANIFEST, 'utf-8'));
  const missing = Object.values(manifest)
    .flat()
    .filter((name) => {
      const stem = name === 'index' ? 'index-skill' : name;
      return !fs.existsSync(path.join(generated, `${stem}.mdx`));
    });
  assert.deepEqual(missing, [], 'every skill in the manifest needs a page');
});
