# Vector Search Experiment

This guide follows the notebook `vector_search_experiment.ipynb`. Each step shows the request as you would run it in OpenSearch Dashboards Dev Tools.

## Learning objective

Compare vector search with keyword search, and explain how `k` and `size` affect the results.

## Prerequisites

- The cluster from the main README is running (`docker compose up`) and the `tmdb` index is loaded (`./index.sh`).
- OpenSearch Dashboards Dev Tools is open at http://localhost:5601/app/dev_tools#/console. To use the notebook instead, install `opensearch-py`.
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

## Part 1: Load the embedding model

Reference: https://docs.opensearch.org/latest/ml-commons-plugin/pretrained-models/

### Step 1: Let ML models run on this node

By default, OpenSearch only runs models on dedicated ML nodes. This cluster has one node, so allow models to run here and relax the memory checks for the small 512 MB heap.

```
PUT _cluster/settings
{
  "persistent": {
    "plugins.ml_commons.only_run_on_ml_node": "false",
    "plugins.ml_commons.model_access_control_enabled": "true",
    "plugins.ml_commons.native_memory_threshold": "99",
    "plugins.ml_commons.jvm_heap_memory_threshold": "100"
  }
}
```

### Step 2: Register and deploy the model

Registering downloads the model, and deploying loads it into memory. Run this only once: running it again deploys another copy and uses up memory.

```
POST _plugins/_ml/models/_register?deploy=true
{
  "name": "huggingface/sentence-transformers/all-MiniLM-L6-v2",
  "version": "1.0.2",
  "model_format": "TORCH_SCRIPT"
}
```

The response contains a `task_id`. Check the task until `state` is `COMPLETED`:

```
GET _plugins/_ml/tasks/<task_id>
```

The completed task contains the `model_id`. Wherever `<model_id>` appears below, use yours.

Registering finishes before deploying does. Check the model until `model_state` is `DEPLOYED`:

```
GET _plugins/_ml/models/<model_id>
```

### Step 3: Test the model

Send one sentence to the model and check that it returns 384 numbers. Every movie will be turned into numbers like these.

```
POST _plugins/_ml/_predict/text_embedding/<model_id>
{
  "text_docs": ["A great white shark terrorizes a beach town."],
  "return_number": true,
  "target_response": ["sentence_embedding"]
}
```

The vector is in `inference_results[0].output[0].data`.

---

## Part 2: Ingest pipeline and vector index

### Step 1: Create the ingest pipeline

```
PUT _ingest/pipeline/tmdb-embedding
{
  "description": "Embed title + overview",
  "processors": [
    { "set": { "field": "embedding_text", "value": "{{title}}. {{overview}}" } },
    {
      "text_embedding": {
        "model_id": "<model_id>",
        "field_map": { "embedding_text": "embedding" }
      }
    }
  ]
}
```

### Step 2: Test the pipeline with a sample document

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

In the response, `docs[0].doc._source` should contain `embedding_text` (title and overview joined) and `embedding` (384 numbers).

### Step 3: Create the `tmdb_vector` index

Create a new index with a `knn_vector` field to hold the 384 numbers. Use a new index instead of changing `tmdb`, so the keyword index stays untouched. `default_pipeline` sends every document written to this index through the embedding pipeline.

```
PUT tmdb_vector
{
  "settings": {
    "index": {
      "knn": true,
      "default_pipeline": "tmdb-embedding",
      "number_of_shards": 1,
      "number_of_replicas": 0
    }
  },
  "mappings": {
    "properties": {
      "title":          { "type": "text", "analyzer": "english" },
      "overview":       { "type": "text", "analyzer": "english" },
      "tagline":        { "type": "text", "analyzer": "english" },
      "cast":           { "type": "text" },
      "directors":      { "type": "text" },
      "genres":         { "type": "keyword" },
      "release_date":   { "type": "date" },
      "vote_average":   { "type": "float" },
      "vote_count":     { "type": "integer" },
      "embedding_text": { "type": "text", "index": false },
      "embedding": {
        "type": "knn_vector",
        "dimension": 384,
        "method": {
          "name": "hnsw",
          "engine": "faiss",
          "space_type": "l2",
          "parameters": { "m": 16, "ef_construction": 128 }
        }
      }
    }
  }
}
```

### Step 4: Reindex the movies into `tmdb_vector`

Reindex to copy every movie from `tmdb` into `tmdb_vector`. Each movie passes through the pipeline on the way. Embedding 8,516 movies takes a few minutes, so it runs in the background.

```
POST _reindex?wait_for_completion=false
{
  "source": { "index": "tmdb", "size": 200 },
  "dest":   { "index": "tmdb_vector" }
}
```

The response contains a `task` ID. Check it until it shows `"completed": true`:

```
GET _tasks/<task>
```

### Step 5: Check the counts

```
POST tmdb_vector/_refresh
GET tmdb/_count
GET tmdb_vector/_count
```

Both counts should match.

---

## Part 3: Vector search

### Step 1: Run a neural search

A `neural` query embeds the query text with the same model and returns the `k` movies whose vectors are closest.

```
GET tmdb_vector/_search
{
  "size": 10,
  "_source": ["title", "overview", "release_date"],
  "query": {
    "neural": {
      "embedding": {
        "query_text": "a giant fish attacks swimmers",
        "model_id": "<model_id>",
        "k": 10
      }
    }
  }
}
```

### Step 2: Fill in the model ID automatically

Create a search pipeline that adds the model ID to `neural` queries:

```
PUT _search/pipeline/tmdb-neural
{
  "request_processors": [
    { "neural_query_enricher": { "default_model_id": "<model_id>" } }
  ]
}
```

Make it the default for every search on `tmdb_vector`:

```
PUT tmdb_vector/_settings
{
  "index.search.default_pipeline": "tmdb-neural"
}
```

From now on, `neural` queries on `tmdb_vector` can leave out `model_id`.

### Step 3: Change `k` and `size`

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

## Part 4: Keyword search vs vector search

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

Run the keyword search from Step 1 and the neural search from Part 3 with the same query text, side by side. Look for movies that appear in only one list, and consider why.

Queries to try:

- `a giant fish attacks swimmers`
- `stealing secrets from people's dreams`

### Experiment ideas

1. Try other values of `k` and `size`.
2. Compare keyword and vector search on your own queries. Where does each one help, and where does it fail?

---

## Clean up

The hybrid, reranking and neural sparse experiments use the model and index from this experiment. Only clean up after finishing them. The original `tmdb` index is not touched.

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
