import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import assert from 'node:assert/strict';
import test from 'node:test';
import ts from 'typescript';

// Compile the pure form logic in memory; no browser, credentials or extra runner needed.
const source = readFileSync(new URL('../src/lib/admin-config.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;
const context = { exports: {} };
runInNewContext(compiled, context);
const { applyGroupDefaults, buildConfigUpdate, configGroups, createConfigRequestTracker, isConfigVerified } = context.exports;
const plain = value => JSON.parse(JSON.stringify(value));

test('saving one group excludes credentials and resets from other groups', () => {
  const draft = { gemini_api_key: 'unsaved-private', qdrant_url: 'http://localhost:6333', qdrant_api_key: '' };
  assert.deepEqual(plain(buildConfigUpdate(4, draft, ['neo4j_password', 'qdrant_timeout'], 'qdrant')), {
    qdrant_url: 'http://localhost:6333', qdrant_api_key: '', reset_fields: ['qdrant_timeout'], config_version: 4,
  });
  assert.equal(draft.gemini_api_key, 'unsaved-private');
});

test('save all preserves explicit false, empty authentication and environment resets', () => {
  assert.deepEqual(plain(buildConfigUpdate(2, { redis_enabled: false, local_llm_api_key: '' }, ['gemini_api_key'])), {
    redis_enabled: false, local_llm_api_key: '', reset_fields: ['gemini_api_key'], config_version: 2,
  });
});

test('an old successful check cannot confirm an edited endpoint', async () => {
  const tracker = createConfigRequestTracker();
  const revision = tracker.begin('qdrant');
  const response = Promise.resolve({ status: 'passed' });
  tracker.invalidate('qdrant_url');
  const result = await response;
  assert.equal(result.status, 'passed');
  assert.equal(tracker.isCurrent('qdrant', revision), false);
});

test('changing embedding invalidates related collection checks only', () => {
  const tracker = createConfigRequestTracker();
  const vector = tracker.begin('qdrant');
  const llm = tracker.begin('llm');
  tracker.invalidate('embedding_model');
  assert.equal(tracker.isCurrent('qdrant', vector), false);
  assert.equal(tracker.isCurrent('llm', llm), true);
});

test('a newer check and discarding changes supersede earlier requests', () => {
  const tracker = createConfigRequestTracker();
  const first = tracker.begin('llm');
  const second = tracker.begin('llm');
  assert.equal(tracker.isCurrent('llm', first), false);
  assert.equal(tracker.isCurrent('llm', second), true);
  tracker.invalidateAll();
  assert.equal(tracker.isCurrent('llm', second), false);
});

test('only a successful current check or live connection earns a verification tick', () => {
  assert.equal(isConfigVerified(undefined, 'connected'), true);
  for (const status of ['unavailable', 'not_checked', 'not_configured', 'disabled', undefined]) {
    assert.equal(isConfigVerified(undefined, status), false);
  }
  assert.equal(isConfigVerified({ result: { status: 'passed' } }), true);
  for (const state of [{}, { checking: true }, { error: 'offline' },
    { result: { status: 'failed' } }, { result: { status: 'disabled' } }, { result: { status: 'not_configured' } }]) {
    assert.equal(isConfigVerified(state, 'connected'), false, 'old live status cannot override an edit or failed check');
  }
});

test('retrieval settings group exposes all 5 top-k and rerank parameters with decimal steps', () => {
  const group = configGroups.find(g => g.id === 'retrieval');
  assert.ok(group, 'retrieval group should exist');
  const keys = group.fields.map(f => f.key);
  assert.deepEqual(plain(keys), [
    'retrieval_top_k',
    'adaptive_score_ratio',
    'adaptive_min_score',
    'coupled_graph_decay',
    'rerank_top_n',
  ]);
  const ratioField = group.fields.find(f => f.key === 'adaptive_score_ratio');
  assert.equal(ratioField.step, 0.01);
  assert.equal(ratioField.min, 0);
  assert.equal(ratioField.max, 1);

  const payload = buildConfigUpdate(
    4,
    { retrieval_top_k: 10, adaptive_score_ratio: 0.6, llm_provider: 'gemini' },
    ['coupled_graph_decay', 'neo4j_uri'],
    'retrieval',
  );
  assert.deepEqual(plain(payload), {
    retrieval_top_k: 10,
    adaptive_score_ratio: 0.6,
    reset_fields: ['coupled_graph_decay'],
    config_version: 4,
  });
});

test('applyGroupDefaults restores retrieval defaults whether saved config differs or only draft changed', () => {
  const group = configGroups.find(g => g.id === 'retrieval');
  assert.deepEqual(plain(group.defaults), {
    retrieval_top_k: 8,
    adaptive_score_ratio: 0.55,
    adaptive_min_score: 0.3,
    coupled_graph_decay: 0.92,
    rerank_top_n: 5,
  });

  // Saved config has customized values -> defaults are queued in draft for saving.
  const fromSavedOverride = applyGroupDefaults(
    group,
    { retrieval_top_k: 14, adaptive_score_ratio: 0.7, adaptive_min_score: 0.3, coupled_graph_decay: 0.85, rerank_top_n: 3 },
    { qdrant_url: 'http://localhost:6333' },
    ['retrieval_top_k', 'neo4j_uri'],
  );
  assert.equal(fromSavedOverride.needsSave, true);
  assert.deepEqual(plain(fromSavedOverride.resets), ['neo4j_uri']);
  assert.deepEqual(plain(fromSavedOverride.draft), {
    qdrant_url: 'http://localhost:6333',
    retrieval_top_k: 8,
    adaptive_score_ratio: 0.55,
    coupled_graph_decay: 0.92,
    rerank_top_n: 5,
  });

  // Saved config already equals defaults, only draft was modified -> draft resets cleanly.
  const fromDraftOnly = applyGroupDefaults(
    group,
    { retrieval_top_k: 8, adaptive_score_ratio: 0.55, adaptive_min_score: 0.3, coupled_graph_decay: 0.92, rerank_top_n: 5 },
    { retrieval_top_k: 12 },
    [],
  );
  assert.equal(fromDraftOnly.needsSave, false);
  assert.deepEqual(plain(fromDraftOnly.draft), {});
});
