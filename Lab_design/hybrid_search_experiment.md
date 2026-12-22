# Hybrid Search Experiment

Run each request below in OpenSearch Dashboards Dev Tools.

## Learning objective

Combine keyword and vector results in one query, and adjust the weights to change the balance between them.

## Prerequisites

- The cluster from the main README is running (`docker compose up`) and the `tmdb` index is loaded (`./index.sh`).
- OpenSearch Dashboards Dev Tools is open at http://localhost:5601/app/dev_tools#/console.
- Python with `opensearch-py` installed (`pip install opensearch-py`), to run `setup.py`.
- The vector search experiment (`vector_search_experiment.md`) is recommended first. It explains embeddings and the `tmdb_vector` index used here.

## Concepts

- **Hybrid search** runs a keyword query and a vector query together and merges the results. Keyword search is reliable for exact words such as names and titles. Vector search can find related movies that use different words, but it can also drift off-topic.
- **Normalization:** BM25 scores and vector scores are on different scales, so they can't simply be added. The normalization processor rescales both to 0–1 (`min_max`), then combines them with weights.
- **RRF** (reciprocal rank fusion) is an alternative that combines results by rank instead of score.
- **`hybrid` query:** holds a list of sub-queries. Each one runs separately, and the search pipeline merges the results.

---

## Setup

From the search experiments folder, run:

```
python setup.py hybrid
```

It sets up everything for vector search (if it isn't already there), plus the `tmdb-hybrid` search pipeline.

---

## Part 1: Look at the hybrid search pipeline

```
GET _search/pipeline/tmdb-hybrid
```

The pipeline rescales each query's scores to 0–1 (`min_max`), then blends them: 30% keyword and 70% vector (`"weights": [0.3, 0.7]`). The weights follow the order of the queries in the `hybrid` query.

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
2. Change the weights. Copy the pipeline from Part 1, change `"weights"` (for example to `[0.7, 0.3]`), and save it back with `PUT _search/pipeline/tmdb-hybrid`. Then rerun the hybrid query and see how the results change.

---

## Clean up

The reranking experiment uses this pipeline. Only clean up after finishing it.

```
DELETE _search/pipeline/tmdb-hybrid
```
