# Neural Sparse Search Experiment

Run each request below in OpenSearch Dashboards Dev Tools.

## Learning objective

Inspect how a sparse model expands text with related words, and compare its results with BM25.

## Prerequisites

- The cluster from the main README is running (`docker compose up`) and the `tmdb` index is loaded (`./index.sh`).
- OpenSearch Dashboards Dev Tools is open at http://localhost:5601/app/dev_tools#/console.
- Python with `opensearch-py` installed (`pip install opensearch-py`), to run `setup.py`.
- The OpenSearch container can reach the internet. The model is downloaded from `artifacts.opensearch.org` the first time.

## Concepts

- **Neural sparse search** sits between keyword and vector search. The model turns text into a weighted list of words, including related words that aren't in the text (for example "shark" → "fish", "ocean"). Matching is still on words, like BM25, but on this expanded list.
- **`rank_features`:** the field type that stores the word → weight pairs, instead of the 384 numbers used for vector search.

---

## Setup

From the search experiments folder, run:

```
python setup.py sparse
```

The sparse model is large, so this takes longer than the vector setup. It creates:

- the ML cluster settings that let models run on this single node
- the neural-sparse-encoding-v1 model, registered and deployed
- the `tmdb-sparse` ingest pipeline (joins title and overview, then expands them into weighted words)
- the `tmdb_sparse` index, with every movie from `tmdb` copied in and expanded

Check that every movie was copied. Both counts should match:

```
GET tmdb/_count
GET tmdb_sparse/_count
```

### Find the model ID

The demos below need the sparse model's ID:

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

The model ID is the `_id` of the hit. Wherever `<sparse_model_id>` appears below, use yours.

---

## Part 1: Neural sparse search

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
