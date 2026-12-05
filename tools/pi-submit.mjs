#!/usr/bin/env node
import { openAsBlob } from 'node:fs';
import { parseArgs } from 'node:util';
import { basename, extname } from 'node:path';

let flags, base, slug, number;
const [command, ...args] = process.argv.slice(2);

async function request(path, options = {}) {
  const response = await fetch(new URL(path, base), { redirect: 'error', signal: AbortSignal.timeout(120_000), ...options });
  const text = await response.text();
  let body; try { body = JSON.parse(text); } catch { body = { error: text }; }
  if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
  return body;
}
function required(name) { if (!flags[name]) throw new Error(`缺少 --${name.replaceAll('_', '-')}`); return flags[name]; }
function integer(value, minimum = 1) { const n = Number(value); if (!/^\d+$/.test(value ?? '') || !Number.isSafeInteger(n) || n < minimum) throw new Error(`无效版本号：${value ?? '未填写'}`); return n; }
function projectPath() { if (!slug) throw new Error('缺少项目 slug'); return `/api/projects/${encodeURIComponent(slug)}`; }
function revisionPath() { return `${projectPath()}/revisions/${integer(number)}`; }
function print(value) { console.log(JSON.stringify(value, null, 2)); }
async function filePart(file) {
  const type = extname(file).toLowerCase() === '.png' ? 'image/png' : extname(file).toLowerCase() === '.glb' ? 'model/gltf-binary' : 'application/octet-stream';
  return openAsBlob(file, { type });
}
async function main() {
  const fields = {
    health: [], projects: [], show: [], revisions: [], revision: [], restore: [],
    'create-project': ['name', 'slug', 'description'], begin: ['instruction', 'base-version'],
    submit: ['glb', 'blend', 'script', 'log', 'front', 'side', 'three-quarter', 'back', 'summary'], fail: ['error'],
    'delete-project': ['confirm', 'dry-run'], 'delete-revision': ['dry-run'],
  };
  if (!Object.hasOwn(fields, command)) throw new Error(`用法：${Object.keys(fields).join(' | ')}（详见 README.md）`);
  const options = { url: { type: 'string' } };
  for (const key of fields[command]) options[key] = key === 'dry-run' ? { type: 'boolean' } : { type: 'string' };
  const parsed = parseArgs({ args, allowPositionals: true, options });
  flags = parsed.values;
  [slug, number] = parsed.positionals;
  const positionals = ['show', 'revisions', 'begin', 'delete-project'].includes(command) ? 1
    : ['revision', 'restore', 'submit', 'fail', 'delete-revision'].includes(command) ? 2 : 0;
  if (parsed.positionals.length !== positionals) throw new Error(`命令 ${command} 需要 ${positionals} 个位置参数（项目 slug、版本号）`);
  base = new URL(flags.url || process.env.BLENDER_WORKER_URL || 'http://127.0.0.1:8097');
  if (base.protocol !== 'http:' || !['localhost', '127.0.0.1', '[::1]'].includes(base.hostname) || base.username || base.password) throw new Error('服务地址必须是本机 HTTP');
  switch (command) {
    case 'health': print(await request('/api/healthz')); return;
    case 'projects': print(await request('/api/projects')); return;
    case 'show': print(await request(projectPath())); return;
    case 'revisions': print(await request(`${projectPath()}/revisions`)); return;
    case 'revision': print(await request(revisionPath())); return;
    case 'restore': print(await request(`${revisionPath()}/restore`, { method: 'POST' })); return;
    case 'create-project': {
      print(await request('/api/projects', { method: 'POST', headers: {'content-type':'application/json'}, body: JSON.stringify({ name: required('name'), slug: required('slug'), description: flags.description || '' }) })); return;
    }
    case 'begin': {
      const baseVersion = integer(flags['base-version'] ?? '0', 0);
      print(await request(`${projectPath()}/revisions`, { method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify({ instruction: required('instruction'), baseVersion }) })); return;
    }
    case 'submit': {
      const endpoint = `${revisionPath()}/artifacts`;
      const form = new FormData();
      form.set('glb', await filePart(required('glb')), basename(flags.glb));
      for (const [flag, field] of [['blend','blend'], ['script','script'], ['log','log'], ['front','preview_front'], ['side','preview_side'], ['three-quarter','preview_three_quarter'], ['back','preview_back']]) {
        if (flags[flag]) form.set(field, await filePart(flags[flag]), basename(flags[flag]));
      }
      form.set('summary', flags.summary || 'Pi 提交构建产物');
      print(await request(endpoint, { method:'POST', body:form })); return;
    }
    case 'delete-project': {
      // the slug has to be repeated so a stale command cannot wipe a project
      const query = new URLSearchParams({ confirm: required('confirm') });
      if (flags['dry-run']) query.set('dry', '1');
      print(await request(`${projectPath()}?${query}`, { method: 'DELETE' })); return;
    }
    case 'delete-revision': {
      const query = flags['dry-run'] ? '?dry=1' : '';
      print(await request(`${revisionPath()}${query}`, { method: 'DELETE' })); return;
    }
    case 'fail': {
      print(await request(`${revisionPath()}/fail`, { method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify({ error: required('error') }) })); return;
    }
  }
}
main().catch((error) => { console.error(`错误：${error.message}`); process.exitCode = 1; });
