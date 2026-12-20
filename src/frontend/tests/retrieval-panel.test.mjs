import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { runInNewContext } from 'node:vm';
import ts from 'typescript';

const require = createRequire(import.meta.url);
function compile(path, overrides = {}) {
  const source = readFileSync(new URL(path, import.meta.url), 'utf8');
  const output = ts.transpileModule(source, {
    compilerOptions: {
      jsx: ts.JsxEmit.ReactJSX,
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2020,
      esModuleInterop: true,
    },
  }).outputText;
  const context = { exports: {}, require: name => overrides[name] || require(name), URLSearchParams };
  runInNewContext(output, context);
  return context.exports;
}

const panel = compile('../src/components/appendices/RetrievalPanel.tsx', {
  '../../lib/api': { api: {}, errorMessage: () => '', appendixDocxUrl: (id) => `/api/appendices/${id}/docx` },
  'next/link': { default: () => null },
});

test('formatRetrievedVia maps vector, ontology and metadata to readable labels', () => {
  assert.equal(panel.formatRetrievedVia(['vector']), 'Vector Qdrant');
  assert.equal(panel.formatRetrievedVia(['ontology', 'metadata']), 'Đồ thị Neo4j, Metadata biểu mẫu');
  assert.equal(panel.formatRetrievedVia(['metadata']), 'Metadata biểu mẫu');
});

test('graphStatusSummary surfaces safe Neo4j hint when unavailable', () => {
  const down = panel.graphStatusSummary({
    status: 'unavailable',
    error_type: 'ServiceUnavailable',
    error_code: 'service_unavailable',
    error_hint: 'Không kết nối được tới Neo4j (AuraDB có thể đang Pause).',
    paths: [], provenance: [], cypher: '', parameters: {},
  });
  assert.equal(down.label, 'Không kết nối được (ServiceUnavailable)');
  assert.match(down.hint, /AuraDB/);

  const ok = panel.graphStatusSummary({ status: 'connected', paths: [], provenance: [], cypher: '', parameters: {} });
  assert.equal(ok.label, 'Đã kết nối');
  assert.equal(ok.hint, undefined);
});
