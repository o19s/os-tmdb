# Vector and Hybrid Search Experiment

This experiment follows the notebook `vector_and_hybrid_search_experiment.ipynb`. Each step below shows the request as you would run it in OpenSearch Dashboards Dev Tools.

## Goals



## Prerequisites

- The cluster from the main README is running (`docker compose up`) and the `tmdb` index is loaded (`./index.sh`).
- OpenSearch Dashboards Dev Tools is open at http://localhost:5601/app/dev_tools#/console. To use the notebook instead, install `opensearch-py`.
- The OpenSearch container can reach the internet. The model is downloaded from `artifacts.opensearch.org` the first time.

The official `opensearchproject/opensearch` image already includes the **k-NN**, **ML Commons** and **Neural Search** plugins, so nothing extra needs installing. To check:

```
GET _cat/plugins?v&h=component
```

You should see `opensearch-knn`, `opensearch-ml` and `opensearch-neural-search` in the list.

## Concepts



---

## Part 1: Load the embedding model

Reference: https://docs.opensearch.org/latest/ml-commons-plugin/pretrained-models/

### Step 1: Let the model run on a single node

Our cluster has one node and no dedicated ML node, so ML Commons has to be allowed to run models on it.

```
PUT _cluster/settings
{
  "persistent": {
    "plugins.ml_commons.only_run_on_ml_node": "false",
    "plugins.ml_commons.model_access_control_enabled": "true",
    "plugins.ml_commons.native_memory_threshold": "99"
  }
}
```

### Step 2: Register and deploy the model

```
POST _plugins/_ml/models/_register?deploy=true
{
  "name": "huggingface/sentence-transformers/all-MiniLM-L6-v2",
  "version": "1.0.2",
  "model_format": "TORCH_SCRIPT"
}
```

The response contains a `task_id`. Check on the task until `state` is `COMPLETED`:

```
GET _plugins/_ml/tasks/<task_id>
```

The completed task contains the `model_id`. Wherever `<model_id>` appears below, use yours.

Registering finishes before deploying does. Check the model until `model_state` is `DEPLOYED`:

```
GET _plugins/_ml/models/<model_id>
```

### Step 3: Test the model

```
POST _plugins/_ml/_predict/text_embedding/<model_id>
{
  "text_docs": ["A great white shark terrorizes a beach town."],
  "return_number": true,
  "target_response": ["sentence_embedding"]
}
```

The vector is in `inference_results[0].output[0].data` and has 384 numbers. The index mapping in Part 2 has to use the same dimension.

---

## Part 2: Vector search

### Step 1: Create the ingest pipeline

The pipeline joins the title and overview into one field, then turns that text into a vector.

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

We create a new index rather than changing `tmdb`, because k-NN must be switched on when an index is created. `default_pipeline` sends every document written to this index through the embedding pipeline.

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

This runs every movie through the model, so it takes a few minutes. It runs in the background.

```
POST _reindex?wait_for_completion=false
{
  "source": { "index": "tmdb", "size": 200 },
  "dest":   { "index": "tmdb_vector" }
}
```

The response contains a `task` ID. To check progress:

```
GET _tasks/<task>
```

When the task shows `"completed": true`, refresh the index and compare the counts:

```
POST tmdb_vector/_refresh
GET tmdb/_count
GET tmdb_vector/_count
```

Both counts should match.

### Step 5: Quick test

Look up one movie to check that it has its text and vector:

```
GET tmdb_vector/_search
{
  "size": 1,
  "query": { "match": { "title": "jaws" } }
}
```

### Step 6: Run a neural search

The `neural` query embeds the query text with the same model and returns the nearest movies.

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

### Step 7: Fill in the model ID automatically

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

### Experiment ideas

1. Change `k` from 10 to other values.
2. Compare BM25 and vector search on a set of queries. Where does vector search win, and why?

---

## Part 3: Hybrid search

### Step 1: Create a hybrid search pipeline

This pipeline combines BM25 and neural search. It rescales each one's scores to 0–1 (`min_max`), then blends them: 30% keyword and 70% vector. The weights follow the order of the queries in the `hybrid` query.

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

### Step 2: Run a hybrid query

```
GET tmdb_vector/_search?search_pipeline=tmdb-hybrid
{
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

### Experiment ideas

1. Run the queries you tested with vector search in Part 2 through hybrid search as well.
2. Change the weights in the normalization processor and see how the results change.

---

## Clean up

Run these to remove everything the experiment created. The original `tmdb` index is not touched.

```
DELETE tmdb_vector
DELETE _search/pipeline/tmdb-hybrid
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
    "plugins.ml_commons.native_memory_threshold": null
  }
}
```
