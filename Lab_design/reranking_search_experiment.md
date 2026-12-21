# Reranking Experiment

This guide follows the notebook `reranking_search_experiment.ipynb`. Each step shows the request as you would run it in OpenSearch Dashboards Dev Tools.

## Learning objective

Rerank keyword, vector and hybrid results with a cross-encoder, and compare the order before and after.

## Prerequisites

- The vector search experiment (`vector_search_experiment.md`) is done. This experiment uses its model, `tmdb_vector` index and `tmdb-neural` pipeline.
- The hybrid search experiment (`hybrid_search_experiment.md`) is done. This experiment uses its `tmdb-hybrid` pipeline.
- OpenSearch Dashboards Dev Tools is open at http://localhost:5601/app/dev_tools#/console. To use the notebook instead, install `opensearch-py`.

## Concepts

- **Bi-encoder vs cross-encoder:** a bi-encoder, the kind used for vector search, embeds the query and each movie separately and then compares the vectors. That's fast enough to search everything. A cross-encoder reads the query and one movie together and outputs a relevance score. It's more accurate but slow, so it only scores a short list.
- **Reranking** is a second pass. A fast search finds the top candidates, then the cross-encoder re-scores only those and reorders them. It can only change the order: it can't find movies the first search missed.
- **`rerank` processor:** runs after the search returns. It sends the query plus each result's title and overview to the cross-encoder, then sorts the results by the new score.

---

## Part 1: Setup

### Step 1: Register and deploy the cross-encoder

Run this only once: running it again deploys another copy and uses up memory.

```
POST _plugins/_ml/models/_register?deploy=true
{
  "name": "huggingface/cross-encoders/ms-marco-MiniLM-L-6-v2",
  "version": "1.0.2",
  "model_format": "TORCH_SCRIPT"
}
```

The response contains a `task_id`. Check the task until `state` is `COMPLETED`:

```
GET _plugins/_ml/tasks/<task_id>
```

### Step 2: Find the model IDs

This experiment needs two model IDs: the cross-encoder and the vector model.

```
POST _plugins/_ml/models/_search
{
  "query": {
    "bool": {
      "must": [
        { "term": { "model_state": "DEPLOYED" } },
        { "term": { "name.keyword": "huggingface/cross-encoders/ms-marco-MiniLM-L-6-v2" } }
      ],
      "must_not": { "exists": { "field": "chunk_number" } }
    }
  }
}
```

```
POST _plugins/_ml/models/_search
{
  "query": {
    "bool": {
      "must": [
        { "term": { "model_state": "DEPLOYED" } },
        { "term": { "name.keyword": "huggingface/sentence-transformers/all-MiniLM-L6-v2" } }
      ],
      "must_not": { "exists": { "field": "chunk_number" } }
    }
  }
}
```

Each model ID is the `_id` of the hit. Use them for `<rerank_model_id>` and `<vector_model_id>` below. If a search returns no hits, the model is still deploying. Wait and try again.

### Step 3: Create the rerank search pipeline

As in the hybrid search experiment, reranking needs a search pipeline. This one works for keyword, vector and hybrid queries:

- `request_processors` fills in the vector model ID (used by vector and hybrid).
- `phase_results_processors` blends keyword and vector scores (used by hybrid only).
- `response_processors` reranks the results with the cross-encoder.

```
PUT _search/pipeline/tmdb-rerank
{
  "request_processors": [
    { "neural_query_enricher": { "default_model_id": "<vector_model_id>" } }
  ],
  "phase_results_processors": [
    {
      "normalization-processor": {
        "normalization": { "technique": "min_max" },
        "combination": {
          "technique": "arithmetic_mean",
          "parameters": { "weights": [0.3, 0.7] }
        }
      }
    }
  ],
  "response_processors": [
    {
      "rerank": {
        "ml_opensearch": { "model_id": "<rerank_model_id>" },
        "context": { "document_fields": ["title", "overview"] }
      }
    }
  ]
}
```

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

```
DELETE _search/pipeline/tmdb-rerank
POST _plugins/_ml/models/<rerank_model_id>/_undeploy
DELETE _plugins/_ml/models/<rerank_model_id>
```
