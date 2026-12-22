# Reranking Experiment

Run each request below in OpenSearch Dashboards Dev Tools.

## Learning objective

Rerank keyword, vector and hybrid results with a cross-encoder, and compare the order before and after.

## Prerequisites

- The cluster from the main README is running (`docker compose up`) and the `tmdb` index is loaded (`./index.sh`).
- OpenSearch Dashboards Dev Tools is open at http://localhost:5601/app/dev_tools#/console.
- Python with `opensearch-py` installed (`pip install opensearch-py`), to run `setup.py`.
- The vector and hybrid search experiments are recommended first. This experiment reranks their results.

## Concepts

- **Bi-encoder vs cross-encoder:** a bi-encoder, the kind used for vector search, embeds the query and each movie separately and then compares the vectors. That's fast enough to search everything. A cross-encoder reads the query and one movie together and outputs a relevance score. It's more accurate but slow, so it only scores a short list.
- **Reranking** is a second pass. A fast search finds the top candidates, then the cross-encoder re-scores only those and reorders them. It can only change the order: it can't find movies the first search missed.
- **`rerank` processor:** runs after the search returns. It sends the query plus each result's title and overview to the cross-encoder, then sorts the results by the new score.

---

## Setup

From the search experiments folder, run:

```
python setup.py rerank
```

It sets up everything for vector and hybrid search (if it isn't already there), plus:

- the ms-marco-MiniLM-L-6-v2 cross-encoder, registered and deployed
- the `tmdb-rerank` search pipeline

---

## Part 1: Look at the rerank search pipeline

```
GET _search/pipeline/tmdb-rerank
```

As in the hybrid search experiment, reranking uses a search pipeline. This one works for keyword, vector and hybrid queries:

- `request_processors` fills in the vector model ID (used by vector and hybrid).
- `phase_results_processors` blends keyword and vector scores (used by hybrid only).
- `response_processors` reranks the results with the cross-encoder.

---

## Part 2: Search with and without reranking

Each search takes the top 20 candidates. Include `title` and `overview` in `_source`, because the reranker reads them. With reranking, the query text also goes in `ext.rerank.query_context`.

Run each pair below and compare the order of the results.

### Keyword

Without reranking:

```
GET tmdb_vector/_search?search_pipeline=_none
{
  "size": 20,
  "_source": ["title", "overview"],
  "query": {
    "multi_match": { "query": "a giant fish attacks swimmers", "fields": ["title^10", "overview"] }
  }
}
```

With reranking:

```
GET tmdb_vector/_search?search_pipeline=tmdb-rerank
{
  "size": 20,
  "_source": ["title", "overview"],
  "query": {
    "multi_match": { "query": "a giant fish attacks swimmers", "fields": ["title^10", "overview"] }
  },
  "ext": { "rerank": { "query_context": { "query_text": "a giant fish attacks swimmers" } } }
}
```

### Vector

Without reranking:

```
GET tmdb_vector/_search?search_pipeline=tmdb-neural
{
  "size": 20,
  "_source": ["title", "overview"],
  "query": {
    "neural": { "embedding": { "query_text": "a giant fish attacks swimmers", "k": 50 } }
  }
}
```

With reranking:

```
GET tmdb_vector/_search?search_pipeline=tmdb-rerank
{
  "size": 20,
  "_source": ["title", "overview"],
  "query": {
    "neural": { "embedding": { "query_text": "a giant fish attacks swimmers", "k": 50 } }
  },
  "ext": { "rerank": { "query_context": { "query_text": "a giant fish attacks swimmers" } } }
}
```

### Hybrid

Without reranking:

```
GET tmdb_vector/_search?search_pipeline=tmdb-hybrid
{
  "size": 20,
  "_source": ["title", "overview"],
  "query": {
    "hybrid": {
      "queries": [
        { "multi_match": { "query": "a giant fish attacks swimmers", "fields": ["title^10", "overview"] } },
        { "neural": { "embedding": { "query_text": "a giant fish attacks swimmers", "k": 50 } } }
      ]
    }
  }
}
```

With reranking:

```
GET tmdb_vector/_search?search_pipeline=tmdb-rerank
{
  "size": 20,
  "_source": ["title", "overview"],
  "query": {
    "hybrid": {
      "queries": [
        { "multi_match": { "query": "a giant fish attacks swimmers", "fields": ["title^10", "overview"] } },
        { "neural": { "embedding": { "query_text": "a giant fish attacks swimmers", "k": 50 } } }
      ]
    }
  },
  "ext": { "rerank": { "query_context": { "query_text": "a giant fish attacks swimmers" } } }
}
```

### Experiment ideas

1. Try your own queries. Which search type gains the most from reranking?
2. Change `size` to give the reranker more or fewer candidates.

---

## Clean up

Find the cross-encoder's model ID (the `_id` of the hit):

```
POST _plugins/_ml/models/_search
{
  "query": {
    "bool": {
      "must": [{ "term": { "name.keyword": "huggingface/cross-encoders/ms-marco-MiniLM-L-6-v2" } }],
      "must_not": { "exists": { "field": "chunk_number" } }
    }
  }
}
```

Then remove what this experiment created:

```
DELETE _search/pipeline/tmdb-rerank
POST _plugins/_ml/models/<rerank_model_id>/_undeploy
DELETE _plugins/_ml/models/<rerank_model_id>
```
