#!/usr/bin/env node
/**
 * Generate skill quick-reference tiles for the docs-site.
 *
 * Self-contained generator for Antigravity (`agy-sdd`): reads
 * `skills/_index.json` and each `skills/{name}/SKILL.md` frontmatter and
 * emits `docs-generated/guides/commands-quick-reference.mdx` using
 * `<CommandTile>` without any Claude-specific `/sdd:` prefixing.
 *
 * Governing: ADR-0029 (Auto-Generate Docusaurus Skill Pages),
 *            ADR-0038 (Antigravity-Native Port),
 *            SPEC-0021 REQ "Hero-Tile Index Page".
 */

const fs = require('fs');
const path = require('path');

const REPO_ROOT = path.join(__dirname, '../..');
const MANIFEST_PATH = path.join(REPO_ROOT, 'skills/_index.json');
const SKILLS_DIR = path.join(REPO_ROOT, 'skills');
const OUTPUT_PATH = path.join(REPO_ROOT, 'docs-generated/guides/commands-quick-reference.mdx');

const ROUTE_OVERRIDES = { index: '/skills/index-skill' };

function parseDescription(raw) {
  const stripped = raw.replace(/^(<!--[\s\S]*?-->\s*)+/, '');
  const fmMatch = stripped.match(/^---\n([\s\S]*?)\n---/);
  if (!fmMatch) return '';
  const match = fmMatch[1].match(/^description:\s*(.+)$/m);
  if (!match) return '';
  return match[1].trim().replace(/^['"]|['"]$/g, '');
}

function truncate(text, max = 140) {
  if (!text || text.length <= max) return text || '';
  const slice = text.slice(0, max);
  const lastSpace = slice.lastIndexOf(' ');
  return (lastSpace > 0 ? slice.slice(0, lastSpace) : slice).trimEnd() + '…';
}

function applyRouteOverrides(mdx) {
  let out = mdx;
  for (const [name, href] of Object.entries(ROUTE_OVERRIDES)) {
    const from = ` href={${JSON.stringify(`/skills/${name}`)}}`;
    const to = ` href={${JSON.stringify(href)}}`;
    if (out.includes(from)) {
      out = out.split(from).join(to);
    }
  }
  return out;
}

function renderQuickReference(manifest, skillsDir) {
  const parts = [
    '---',
    'title: "Skills Quick Reference"',
    'sidebar_label: "Quick Reference"',
    'description: "Grouped quick reference for all Antigravity SDD skills."',
    '---',
    '',
    '# Skills Quick Reference',
    '',
    'Invoke any skill in Antigravity by name (for example `sdd-adr`) or by describing the task in natural language.',
    '',
  ];

  for (const [groupName, names] of Object.entries(manifest)) {
    parts.push(`## ${groupName}`);
    parts.push('');
    parts.push('<div className="command-tiles">');
    for (const name of names) {
      const skillMd = path.join(skillsDir, name, 'SKILL.md');
      const desc = fs.existsSync(skillMd)
        ? truncate(parseDescription(fs.readFileSync(skillMd, 'utf-8')))
        : '';
      const href = ROUTE_OVERRIDES[name] || `/skills/${name}`;
      parts.push(
        `  <CommandTile name={${JSON.stringify(name)}} description={${JSON.stringify(desc)}} href={${JSON.stringify(href)}} />`,
      );
    }
    parts.push('</div>');
    parts.push('');
  }

  return parts.join('\n');
}

function main() {
  if (!fs.existsSync(MANIFEST_PATH)) {
    console.log('  Skipped: skills/_index.json not found');
    return;
  }
  const manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, 'utf-8'));
  const mdx = applyRouteOverrides(renderQuickReference(manifest, SKILLS_DIR));
  fs.mkdirSync(path.dirname(OUTPUT_PATH), { recursive: true });
  fs.writeFileSync(OUTPUT_PATH, mdx);
  console.log('  Generated skill tiles → docs-generated/guides/commands-quick-reference.mdx');
}

if (require.main === module) main();
module.exports = { main, applyRouteOverrides, renderQuickReference, ROUTE_OVERRIDES };
