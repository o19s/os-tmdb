# Hybrid Search Experiment

This guide follows the notebook `hybrid_search_experiment.ipynb`. Each step shows the request as you would run it in OpenSearch Dashboards Dev Tools.

## Learning objective

Combine keyword and vector results in one query, and adjust the weights to change the balance between them.

## Prerequisites

- The vector search experiment (`vector_search_experiment.md`) is done. This experiment uses its all-MiniLM-L6-v2 model and `tmdb_vector` index.
- OpenSearch Dashboards Dev Tools is open at http://localhost:5601/app/dev_tools#/console. To use the notebook instead, install `opensearch-py`.

## Concepts

- **Hybrid search** runs a keyword query and a vector query together and merges the results. Keyword search is reliable for exact words such as names and titles. Vector search can find related movies that use different words, but it can also drift off-topic.
- **Normalization:** BM25 scores and vector scores are on different scales, so they can't simply be added. The normalization processor rescales both to 0–1 (`min_max`), then combines them with weights.
- **RRF** (reciprocal rank fusion) is an alternative that combines results by rank instead of score.
- **`hybrid` query:** holds a list of sub-queries. Each one runs separately, and the search pipeline merges the results.

---

## Part 1: Setup

### Step 1: Find the model ID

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

The model ID is the `_id` of the hit. Wherever `<model_id>` appears below, use yours.

### Step 2: Create a hybrid search pipeline

This pipeline rescales each query's scores to 0–1 (`min_max`), then blends them: 30% keyword and 70% vector. The weights follow the order of the queries in the `hybrid` query.

```
PUT _search/pipeline/tmdb-hybrid
{
  "request_processors": [
    { "neural_query_enricher": { "default_model_id": "<model_id>" } }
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
  ]
}
```

---

## Part 2: Hybrid search

### Step 1: Run a hybrid query

The first query is keyword (BM25), and the second is vector.

```
GET tmdb_vector/_search?search_pipeline=tmdb-hybrid
{
  "size": 10,
  "_source": ["title"],
  "query": {
    "hybrid": {
      "queries": [
        {
          "multi_match": {
            "query": "Tom Hanks stranded on an island",
            "fields": ["title^10", "overview", "cast^2"]
          }
        },
        {
          "neural": {
            "embedding": { "query_text": "Tom Hanks stranded on an island", "k": 50 }
          }
        }
      ]
    }
  }
}
```

Run it again with `a giant fish attacks swimmers` in both places.

### Experiment ideas

1. Run the queries you tested in the vector search experiment through hybrid search as well.
2. Change the weights in the normalization processor, for example to `[0.7, 0.3]`, and see how the results change.

---

## Clean up

The reranking experiment uses this pipeline. Only clean up after finishing it.

```
DELETE _search/pipeline/tmdb-hybrid
```
