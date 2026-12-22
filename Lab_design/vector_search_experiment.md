# Vector Search Experiment

Run each request below in OpenSearch Dashboards Dev Tools.

## Learning objective

Compare vector search with keyword search, and explain how `k` and `size` affect the results.

## Prerequisites

- The cluster from the main README is running (`docker compose up`) and the `tmdb` index is loaded (`./index.sh`).
- OpenSearch Dashboards Dev Tools is open at http://localhost:5601/app/dev_tools#/console.
- Python with `opensearch-py` installed (`pip install opensearch-py`), to run `setup.py`.
- The OpenSearch container can reach the internet. The model is downloaded from `artifacts.opensearch.org` the first time.

The official `opensearchproject/opensearch` image already includes the **k-NN**, **ML Commons** and **Neural Search** plugins. To check:

```
GET _cat/plugins?v&h=component
```

You should see `opensearch-knn`, `opensearch-ml` and `opensearch-neural-search` in the list.

## Concepts

- **Vector search** turns text into numbers (embeddings) and returns the movies closest to the query. Close often means related, but not always.
- **Embedding model:** OpenSearch can run small ML models itself. This experiment uses all-MiniLM-L6-v2, which turns text into 384 numbers.
- **Ingest pipeline:** runs on each document as it's indexed. Here it joins the title and overview and sends them to the model, so vectors are created automatically.
- **Search pipeline:** changes a request before it runs. The `neural_query_enricher` fills in the model ID, so queries don't need to include it.
- **`k` vs `size`:** `k` is the number of nearest neighbours found, and `size` is the number of results returned. A search can't return more results than it found.

---

## Setup

From the search experiments folder, run:

```
python setup.py vector
```

It takes a few minutes and creates:

- the ML cluster settings that let models run on this single node
- the all-MiniLM-L6-v2 embedding model, registered and deployed
- the `tmdb-embedding` ingest pipeline (joins title and overview, then embeds them)
- the `tmdb_vector` index, with every movie from `tmdb` copied in and embedded
- the `tmdb-neural` search pipeline, set as the default for `tmdb_vector`

Check that every movie was copied. Both counts should match:

```
GET tmdb/_count
GET tmdb_vector/_count
```

---

## Part 1: Look at the setup

### Step 1: Run a movie through the ingest pipeline

Run one movie through the pipeline. Check that it has a vector with 384 numbers.

```
POST _ingest/pipeline/tmdb-embedding/_simulate
{
  "docs": [
    {
      "_source": {
        "title": "Jaws",
        "overview": "When an insatiable great white shark terrorizes the townspeople of Amity Island..."
      }
    }
  ]
}
```

In the response, `docs[0].doc._source` contains `embedding_text` (title and overview joined) and `embedding` (384 numbers).

### Step 2: Look at a stored movie

```
GET tmdb_vector/_search?search_pipeline=_none
{
  "size": 1,
  "query": { "match": { "title": "jaws" } }
}
```

---

## Part 2: Vector search

### Step 1: Run a neural search

A `neural` query embeds the query text with the same model and returns the `k` movies whose vectors are closest. The `tmdb-neural` search pipeline fills in the model ID.

```
GET tmdb_vector/_search
{
  "size": 10,
  "_source": ["title", "overview", "release_date"],
  "query": {
    "neural": {
      "embedding": {
        "query_text": "a giant fish attacks swimmers",
        "k": 10
      }
    }
  }
}
```

### Step 2: Change `k` and `size`

Repeat the search with `k: 3` and `size: 10`. Only 3 results come back, because a search can't return more results than it found.

```
GET tmdb_vector/_search
{
  "size": 10,
  "_source": ["title", "overview", "release_date"],
  "query": {
    "neural": {
      "embedding": {
        "query_text": "a giant fish attacks swimmers",
        "k": 3
      }
    }
  }
}
```

---

## Part 3: Keyword search vs vector search

Keyword search (BM25) scores movies by the words they share with the query. Vector search scores them by how close their embeddings are, which can surface related movies that use different words. It can also return results that look similar to the model but aren't relevant.

### Step 1: Run a keyword search

`search_pipeline=_none` turns off the default search pipeline, so this is a plain BM25 search.

```
GET tmdb_vector/_search?search_pipeline=_none
{
  "_source": ["title"],
  "query": {
    "multi_match": {
      "query": "a giant fish attacks swimmers",
      "fields": ["title^10", "overview"]
    }
  }
}
```

### Step 2: Compare keyword and vector results

Run the keyword search from Step 1 and the neural search from Part 2 with the same query text, side by side. Look for movies that appear in only one list, and consider why.

Queries to try:

- `a giant fish attacks swimmers`
- `stealing secrets from people's dreams`

### Experiment ideas

1. Try other values of `k` and `size`.
2. Compare keyword and vector search on your own queries. Where does each one help, and where does it fail?

---

## Clean up

The hybrid and reranking experiments use the model and index from this experiment. Only clean up after finishing them. The original `tmdb` index is not touched.

Find the model ID (the `_id` of the hit):

```
POST _plugins/_ml/models/_search
{
  "query": {
    "bool": {
      "must": [{ "term": { "name.keyword": "huggingface/sentence-transformers/all-MiniLM-L6-v2" } }],
      "must_not": { "exists": { "field": "chunk_number" } }
    }
  }
}
```

Then remove everything this experiment created:

```
DELETE tmdb_vector
DELETE _search/pipeline/tmdb-neural
DELETE _ingest/pipeline/tmdb-embedding
POST _plugins/_ml/models/<model_id>/_undeploy
DELETE _plugins/_ml/models/<model_id>
```

To put the ML Commons cluster settings back to their defaults:

```
PUT _cluster/settings
{
  "persistent": {
    "plugins.ml_commons.only_run_on_ml_node": null,
    "plugins.ml_commons.model_access_control_enabled": null,
    "plugins.ml_commons.native_memory_threshold": null,
    "plugins.ml_commons.jvm_heap_memory_threshold": null
  }
}
```
