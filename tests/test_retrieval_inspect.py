"""Retrieval inspection uses vector/graph stores and never an LLM provider."""
import json
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from neo4j.exceptions import (
    AuthError,
    ClientError,
    DatabaseUnavailable,
    Forbidden,
    ReadServiceUnavailable,
    RoutingServiceUnavailable,
    ServiceUnavailable,
    TokenExpired,
)
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from src.backend.app.main import create_app
from labor_rag.appendices.runtime import AppendixCatalog
from labor_rag.ingest.chunk_schema import point_id
from labor_rag.retrieval.inspect import APPENDIX_PATHS, RetrievalInspector, classify_graph_error


class Graph:
    def __init__(self, unavailable=False):
        self.unavailable = unavailable
        self.calls = []

    def session(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def run(self, cypher, **parameters):
        self.calls.append((cypher, parameters))
        if self.unavailable:
            raise ServiceUnavailable('https://secret.example/?key=must-not-leak')
        if cypher == APPENDIX_PATHS:
            if parameters['seeds'] or parameters['direct_ids']:
                return [{'seed_chunk_id': 'law:d147', 'appendix_id': appendix_id,
                         'nodes': [{'id': 'law:d147', 'article_number': '147'}, {'id': appendix_id, 'appendix_id': appendix_id}],
                         'edges': [{'source': 'law:d147', 'target': appendix_id, 'type': 'CITES_COMPONENT'}]}
                        for appendix_id in ['circular:pl3', 'circular:pl1']]
        return []


@pytest.fixture
def setup_inspector(tmp_path):
    catalog = AppendixCatalog(tmp_path)
    catalog.items = {
        'circular:pl3': {'appendix_id': 'circular:pl3', 'number': 'III', 'document_id': 'circular',
                         'title': 'Work list', 'kind': 'reference', 'review_status': 'reviewed',
                         'still_valid': True, 'artifact_ids': []},
        'circular:pl1': {'appendix_id': 'circular:pl1', 'number': 'I', 'document_id': 'circular',
                         'title': 'Form', 'kind': 'form', 'review_status': 'reviewed',
                         'still_valid': True, 'artifact_ids': []},
    }
    store = QdrantClient(':memory:')
    store.create_collection('legal_test', vectors_config=VectorParams(size=2, distance=Distance.COSINE))
    payloads = [
        {'chunk_id': 'law:d147', 'document_id': 'law', 'meta_dieu': '147', 'text': 'Article 147'},
        {'chunk_id': 'circular:pl3:p1', 'appendix_id': 'circular:pl3', 'document_id': 'circular',
         'chunk_type': 'appendix', 'text': 'FIRST PAGE FROM QDRANT', 'locator': {'start': 0}},
        {'chunk_id': 'circular:pl3:p2', 'appendix_id': 'circular:pl3', 'document_id': 'circular',
         'chunk_type': 'appendix', 'text': 'SECOND PAGE FROM QDRANT', 'locator': {'start': 50}},
        {'chunk_id': 'circular:pl3:p3', 'appendix_id': 'circular:pl3', 'document_id': 'circular',
         'chunk_type': 'appendix', 'text': 'EXPIRED', 'effective_to_date': '2000-01-01'},
        {'chunk_id': 'circular:pl4:p1', 'appendix_id': 'circular:pl4', 'document_id': 'circular',
         'chunk_type': 'appendix', 'text': 'UNRELATED APPENDIX'},
    ]
    points = []
    for index, payload in enumerate(payloads):
        payload.setdefault('still_valid', True)
        payload.setdefault('effective_from_date', None)
        payload.setdefault('effective_to_date', None)
        vector = [1.0, 0.0] if index in [0, 3] else [0.0, 1.0]
        points.append(PointStruct(id=point_id(payload['chunk_id']), vector=vector, payload=payload))
        catalog.chunks[payload['chunk_id']] = {**payload, 'text': 'LOCAL CONTENT MUST NOT BE USED'}
    store.upsert('legal_test', points=points)
    graph = Graph()
    closed = []
    retriever = SimpleNamespace(model=SimpleNamespace(encode=lambda *args, **kwargs: [1.0, 0.0]),
                                qdrant=store, neo4j=graph, collection='legal_test', close=lambda: closed.append(True))
    inspector = RetrievalInspector(catalog, retriever)
    yield inspector, store, graph, closed
    store.close()


def test_retrieves_graph_linked_chunks_with_validity_and_real_content(setup_inspector):
    inspector, _, graph, _ = setup_inspector
    result = inspector.inspect('work affecting development', top_k=1)
    assert result['llm_used'] is False
    assert result['vector_hits'][0]['chunk_id'] == 'law:d147'
    assert graph.calls[0][1]['seeds'] == [{'chunk_id': 'law:d147', 'document_id': 'law', 'article_number': '147'}]
    appendix = next(a for a in result['appendices'] if a['appendix_id'] == 'circular:pl3')
    assert appendix['retrieved_via'] == ['ontology'] and appendix['vector_score'] is None
    assert [c['text'] for c in appendix['chunks']] == ['FIRST PAGE FROM QDRANT', 'SECOND PAGE FROM QDRANT']
    assert all(c['score'] is None and 'chunk_id=' in c['view_url'] for c in appendix['chunks'])
    form = next(a for a in result['appendices'] if a['kind'] == 'form')
    assert form['chunks'] == []
    assert 'circular:pl4' not in {a['appendix_id'] for a in result['appendices']}


def test_graph_failure_keeps_vector_results_without_inventing_links(setup_inspector):
    inspector, _, graph, _ = setup_inspector
    graph.unavailable = True
    result = inspector.inspect('query', top_k=1)
    assert result['vector_hits'] and result['graph']['status'] == 'unavailable'
    assert result['graph']['paths'] == [] and result['appendices'] == []
    assert result['warnings']
    assert 'must-not-leak' not in json.dumps(result)


def test_retrieve_endpoint_reuses_inspector_without_importing_llm(setup_inspector, monkeypatch):
    inspector, _, _, closed = setup_inspector
    for name in ['labor_rag.generation.llm_client', 'google.genai', 'openai', 'anthropic']:
        monkeypatch.setitem(sys.modules, name, None)
    calls = []
    def factory():
        calls.append(True)
        return inspector
    with TestClient(create_app(inspector.catalog, retrieval_factory=factory)) as client:
        for _ in range(2):
            response = client.post('/api/retrieve', json={'question': ' work ', 'top_k': 1})
            assert response.status_code == 200
            assert response.json()['question'] == 'work'
            assert response.json()['llm_used'] is False
            assert 'answer' not in response.json()
        assert client.post('/api/retrieve', json={'question': '  '}).status_code == 422
        assert client.post('/api/retrieve', json={'question': 'x', 'top_k': 21}).status_code == 422
    assert len(calls) == len(closed) == 1


def test_qdrant_failure_reports_stage_without_secrets(setup_inspector):
    inspector, _, _, _ = setup_inspector
    def fail(**kwargs):
        raise RuntimeError('private-api-key')
    inspector.retriever.qdrant.query_points = fail
    with TestClient(create_app(inspector.catalog, retrieval_factory=lambda: inspector)) as client:
        response = client.post('/api/retrieve', json={'question': 'work'})
    assert response.status_code == 503
    assert 'vector_search' in response.json()['detail']
    assert 'private-api-key' not in response.text


def test_form_query_finds_usable_forms_via_metadata_even_when_neo4j_unavailable(setup_inspector):
    inspector, _, graph, _ = setup_inspector
    inspector.catalog.items['circular:pl1'].update(
        title='Mẫu văn bản đề nghị sử dụng người chưa đủ 13 tuổi',
        forms=['01'],
        text='Mẫu số 01 văn bản đề nghị sử dụng người chưa đủ 13 tuổi',
        document_number='09/2020/TT-BLĐTBXH',
    )
    inspector.catalog.items['circular:pl9'] = {
        'appendix_id': 'circular:pl9', 'number': 'IX', 'document_id': 'circular',
        'document_number': '09/2020/TT-BLĐTBXH', 'title': 'Mẫu văn bản đề nghị chưa rà soát',
        'kind': 'form', 'forms': ['09'], 'text': 'Mẫu đề nghị chưa rà soát',
        'review_status': 'needs_review', 'still_valid': True, 'artifact_ids': [],
    }
    graph.unavailable = True
    result = inspector.inspect('Cho tôi mẫu văn bản đề nghị sử dụng người chưa đủ 13 tuổi', top_k=1)
    assert result['graph']['status'] == 'unavailable'
    assert result['graph']['paths'] == []
    assert result['appendix_fetch_status'] == 'skipped'
    ids = [a['appendix_id'] for a in result['appendices']]
    assert ids == ['circular:pl1']
    assert result['appendices'][0]['retrieved_via'] == ['metadata']
    assert result['appendices'][0]['chunks'] == []


def test_form_matched_by_ontology_and_metadata_is_deduplicated(setup_inspector):
    inspector, _, _, _ = setup_inspector
    inspector.catalog.items['circular:pl1'].update(
        title='Mẫu văn bản đề nghị',
        forms=['01'],
        text='Mẫu số 01 văn bản đề nghị',
        document_number='09/2020/TT-BLĐTBXH',
    )
    result = inspector.inspect('Cho tôi mẫu văn bản đề nghị', top_k=1)
    matches = [a for a in result['appendices'] if a['appendix_id'] == 'circular:pl1']
    assert len(matches) == 1
    assert matches[0]['retrieved_via'] == ['ontology', 'metadata']


@pytest.mark.parametrize('exc,expected_code,hint_fragment', [
    (ServiceUnavailable('bolt://secret-host:7687'), 'service_unavailable', 'AuraDB'),
    (RoutingServiceUnavailable('bolt://secret-routing'), 'service_unavailable', 'AuraDB'),
    (ReadServiceUnavailable('bolt://secret-read'), 'service_unavailable', 'AuraDB'),
    (DatabaseUnavailable('secret-db-down'), 'service_unavailable', 'AuraDB'),
    (AuthError('bad-password-secret'), 'authentication', 'xác thực'),
    (TokenExpired('secret-token'), 'authentication', 'xác thực'),
    (ClientError('secret-db-error'), 'query_error', 'database'),
    (Forbidden('secret-forbidden'), 'query_error', 'database'),
    (TimeoutError('secret-timeout'), 'timeout', 'thời gian'),
    (RuntimeError('secret-generic'), 'unavailable', 'Neo4j'),
])
def test_classify_graph_error_returns_safe_code_and_hint(exc, expected_code, hint_fragment):
    code, hint = classify_graph_error(exc)
    assert code == expected_code
    assert hint_fragment.lower() in hint.lower()
    assert 'secret' not in hint


def test_metadata_form_results_preserve_find_relevance_order(setup_inspector):
    inspector, _, graph, _ = setup_inspector
    inspector.catalog.items.pop('circular:pl1', None)
    inspector.catalog.items['a-early:pl1'] = {
        'appendix_id': 'a-early:pl1', 'number': 'I', 'document_id': 'a-early',
        'document_number': '01/2020/TT-BLĐTBXH', 'title': 'Mẫu báo cáo chung',
        'kind': 'form', 'forms': ['01'], 'text': 'Mẫu báo cáo chung',
        'review_status': 'reviewed', 'still_valid': True, 'artifact_ids': [],
    }
    inspector.catalog.items['z-exact:pl2'] = {
        'appendix_id': 'z-exact:pl2', 'number': 'II', 'document_id': 'z-exact',
        'document_number': '09/2020/TT-BLĐTBXH', 'title': 'Mẫu số 02 báo cáo tai nạn',
        'kind': 'form', 'forms': ['02'], 'text': 'Mẫu số 02 báo cáo tai nạn',
        'review_status': 'reviewed', 'still_valid': True, 'artifact_ids': [],
    }
    graph.unavailable = True
    result = inspector.inspect('Cho tôi mẫu số 02 báo cáo tai nạn', top_k=1)
    ids = [a['appendix_id'] for a in result['appendices']]
    assert ids[0] == 'z-exact:pl2'


def test_graph_failure_exposes_safe_diagnostic_fields(setup_inspector):
    inspector, _, graph, _ = setup_inspector
    graph.unavailable = True
    result = inspector.inspect('query', top_k=1)
    assert result['graph']['error_type'] == 'ServiceUnavailable'
    assert result['graph']['error_code'] == 'service_unavailable'
    assert 'AuraDB' in result['graph']['error_hint']
    assert 'must-not-leak' not in json.dumps(result)
