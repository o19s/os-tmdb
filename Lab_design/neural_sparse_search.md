# Neural Sparse Search Experiment

This guide follows the notebook `neural_sparse_search.ipynb`. Each step shows the request as you would run it in OpenSearch Dashboards Dev Tools.

## Learning objective

Inspect how a sparse model expands text with related words, and compare its results with BM25.

## Prerequisites

- The cluster from the main README is running (`docker compose up`) and the `tmdb` index is loaded (`./index.sh`).
- The ML cluster settings from Part 1, Step 1 of the vector search experiment (`vector_search_experiment.md`) are applied.
- OpenSearch Dashboards Dev Tools is open at http://localhost:5601/app/dev_tools#/console. To use the notebook instead, install `opensearch-py`.
- The OpenSearch container can reach the internet. The model is downloaded from `artifacts.opensearch.org` the first time.

## Concepts

- **Neural sparse search** sits between keyword and vector search. The model turns text into a weighted list of words, including related words that aren't in the text (for example "shark" → "fish", "ocean"). Matching is still on words, like BM25, but on this expanded list.
- **`rank_features`:** the field type that stores the word → weight pairs, instead of the 384 numbers used for vector search.

---

## Part 1: Setup

The steps are the same as for vector search: register a model, create an ingest pipeline and a new index, then reindex.

### Step 1: Register and deploy the sparse model

Run this only once: running it again deploys another copy and uses up memory.

```
POST _plugins/_ml/models/_register?deploy=true
{
  "name": "amazon/neural-sparse/opensearch-neural-sparse-encoding-v1",
  "version": "1.0.1",
  "model_format": "TORCH_SCRIPT"
}
```

The response contains a `task_id`. Check the task until `state` is `COMPLETED`:

```
GET _plugins/_ml/tasks/<task_id>
```

### Step 2: Find the model ID

```
POST _plugins/_ml/models/_search
{
  "query": {
    "bool": {
      "must": [
        { "term": { "model_state": "DEPLOYED" } },
        { "term": { "name.keyword": "amazon/neural-sparse/opensearch-neural-sparse-encoding-v1" } }
      ],
      "must_not": { "exists": { "field": "chunk_number" } }
    }
  }
}
```

The model ID is the `_id` of the hit. Wherever `<sparse_model_id>` appears below, use yours. If there are no hits, the model is still deploying. Wait and try again.

### Step 3: Create the ingest pipeline

```
PUT _ingest/pipeline/tmdb-sparse
{
  "processors": [
    { "set": { "field": "embedding_text", "value": "{{title}}. {{overview}}" } },
    {
      "sparse_encoding": {
        "model_id": "<sparse_model_id>",
        "field_map": { "embedding_text": "sparse_embedding" }
      }
    }
  ]
}
```

### Step 4: Create the `tmdb_sparse` index

```
PUT tmdb_sparse
{
  "settings": {
    "index": {
      "default_pipeline": "tmdb-sparse",
      "number_of_shards": 1,
      "number_of_replicas": 0
    }
  },
  "mappings": {
    "properties": {
      "title":            { "type": "text", "analyzer": "english" },
      "overview":         { "type": "text", "analyzer": "english" },
      "sparse_embedding": { "type": "rank_features" }
    }
  }
}
```

### Step 5: Reindex the movies into `tmdb_sparse`

The sparse model is bigger, so this reindex takes longer than the vector one.

```
POST _reindex?wait_for_completion=false
{
  "source": { "index": "tmdb", "size": 50 },
  "dest":   { "index": "tmdb_sparse" }
}
```

The response contains a `task` ID. Check it until it shows `"completed": true`:

```
GET _tasks/<task>
```

### Step 6: Check the counts

```
POST tmdb_sparse/_refresh
GET tmdb/_count
GET tmdb_sparse/_count
```

Both counts should match.

---

## Part 2: Neural sparse search

### Demo 1: What words did the model give Jaws?

View the words the model stored for Jaws. Some come from the text, and others are words the model added.

```
GET tmdb_sparse/_search
{
  "size": 1,
  "_source": ["title", "sparse_embedding"],
  "query": { "match": { "title": "jaws" } }
}
```

The words and their weights are in `_source.sparse_embedding`.

### Demo 2: What words does the model give a query?

Run the query through the same model. Look for words that aren't in the query text.

```
POST _plugins/_ml/_predict/sparse_encoding/<sparse_model_id>
{
  "text_docs": ["a giant fish attacks swimmers"]
}
```

The words and their weights are in `inference_results[0].output[0].dataAsMap.response[0]`.

### Demo 3: BM25 vs neural sparse

A movie matches when it shares expanded words with the query. Run both searches and compare the results.

BM25:

```
GET tmdb_sparse/_search
{
  "size": 10,
  "_source": ["title"],
  "query": {
    "multi_match": { "query": "a giant fish attacks swimmers", "fields": ["title^10", "overview"] }
  }
}
```

Neural sparse:

```
GET tmdb_sparse/_search
{
  "size": 10,
  "_source": ["title", "sparse_embedding"],
  "query": {
    "neural_sparse": {
      "sparse_embedding": {
        "query_text": "a giant fish attacks swimmers",
        "model_id": "<sparse_model_id>"
      }
    }
  }
}
```

To see why a movie matched, compare its `sparse_embedding` with the query's words from Demo 2. The words they share with high weights contribute the most to the score.

### Experiment ideas

1. Try a query where BM25 struggles because the movies use different words, and see if neural sparse does better.
2. Run Demo 2 on your own queries and look at which words the model adds.

---

## Clean up

The original `tmdb` index is not touched.

```
DELETE tmdb_sparse
DELETE _ingest/pipeline/tmdb-sparse
POST _plugins/_ml/models/<sparse_model_id>/_undeploy
DELETE _plugins/_ml/models/<sparse_model_id>
```
