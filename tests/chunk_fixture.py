def source_meta(doc_id):
    return dict(doc_id=doc_id, event_id="event:" + doc_id, source_id="test", source_name="테스트 공시",
                source_url="https://example.org/" + doc_id, authority_tier="T1",
                facets={"domain": ["CORP"], "desk": ["CORP.SEMI"], "geo": ["KR"]},
                published_at="2026-12-20T00:00:00Z", ingested_at="2026-12-20T01:00:00Z")
