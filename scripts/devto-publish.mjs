#!/usr/bin/env node
// Publish/update every src/content/blog/*.md to dev.to.
// Tracks slug -> article id in .devto-sync.json so re-runs update, not duplicate.

import { readFile, writeFile, readdir } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import path from 'node:path';
import matter from 'gray-matter';

const TOKEN = process.env.DEVTO_TOKEN;
const BLOG_DIR = process.env.POSTS_DIR || 'src/content/blog';
const CANONICAL_BASE = process.env.CANONICAL_BASE || 'https://jagadeeshnagella.github.io/blog';
const MAP_FILE = '.devto-sync.json';
const API = 'https://dev.to/api';
const PUBLISHED = (process.env.DEVTO_PUBLISHED || 'true').toLowerCase() !== 'false';

if (!TOKEN) {
  console.error('DEVTO_TOKEN required.');
  process.exit(1);
}

async function api(method, pathname, body) {
  const res = await fetch(`${API}${pathname}`, {
    method,
    headers: {
      'api-key': TOKEN,
      'Content-Type': 'application/json',
      'Accept': 'application/vnd.forem.api-v1+json',
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`HTTP ${res.status}: ${text.slice(0, 500)}`);
  return JSON.parse(text);
}

async function loadMap() {
  try { return JSON.parse(await readFile(MAP_FILE, 'utf8')); }
  catch { return {}; }
}

const hashContent = s => createHash('sha256').update(s).digest('hex').slice(0, 16);

// dev.to tag rule: lowercase alphanumeric only, 4 max.
const tagList = tags => (tags || [])
  .map(t => String(t).toLowerCase().replace(/[^a-z0-9]/g, ''))
  .filter(Boolean)
  .slice(0, 4);

async function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

async function main() {
  const map = await loadMap();
  const files = (await readdir(BLOG_DIR)).filter(f => f.endsWith('.md') || f.endsWith('.mdx'));
  let changed = false;

  for (const file of files) {
    const full = path.join(BLOG_DIR, file);
    const raw = await readFile(full, 'utf8');
    const { data, content } = matter(raw);
    const slug = data.slug || file.replace(/\.(md|mdx)$/, '');
    const title = data.title || slug;
    const description = data.description || undefined;
    const tags = tagList(data.tags);
    const mainImage = typeof data.coverImage === 'string' && /^https?:\/\//.test(data.coverImage)
      ? data.coverImage : undefined;
    const canonical = `${CANONICAL_BASE.replace(/\/$/, '')}/${slug}/`;
    const hash = hashContent(content + JSON.stringify({ title, description, tags, mainImage, canonical }));

    const article = {
      title,
      body_markdown: content,
      published: PUBLISHED,
      tags,
      canonical_url: canonical,
      description,
      main_image: mainImage,
    };

    const existing = map[slug];
    if (existing && existing.hash === hash) {
      console.log(`skip (unchanged): ${slug}`);
      continue;
    }

    try {
      let result;
      if (!existing) {
        result = await api('POST', '/articles', { article });
        console.log(`published: ${slug} -> ${result.url}`);
      } else {
        result = await api('PUT', `/articles/${existing.id}`, { article });
        console.log(`updated: ${slug} -> ${result.url}`);
      }
      map[slug] = { id: result.id, hash, url: result.url };
      changed = true;
      await sleep(3500); // dev.to rate limit: 10 req / 30s.
    } catch (e) {
      console.error(`fail: ${slug}: ${e.message}`);
      process.exitCode = 1;
    }
  }

  if (changed) await writeFile(MAP_FILE, JSON.stringify(map, null, 2) + '\n');
}

main().catch(e => { console.error(e); process.exit(1); });
