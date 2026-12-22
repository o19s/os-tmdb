"""
Setup for the search experiments.

Run the part you need:

    python setup.py vector    # vector search
    python setup.py hybrid    # hybrid search (also sets up vector)
    python setup.py rerank    # reranking (also sets up vector and hybrid)
    python setup.py sparse    # neural sparse search
    python setup.py all       # everything

It is safe to run more than once: anything that already exists is skipped.
Needs: the cluster running (docker compose up), the tmdb index loaded (./index.sh),
and opensearch-py installed (pip install opensearch-py).
"""
import sys
import time

from opensearchpy import OpenSearch

client = OpenSearch(hosts=[{"host": "localhost", "port": 9200}], use_ssl=False, timeout=60)

VECTOR_MODEL = "huggingface/sentence-transformers/all-MiniLM-L6-v2"
RERANK_MODEL = "huggingface/cross-encoders/ms-marco-MiniLM-L-6-v2"
SPARSE_MODEL = "amazon/neural-sparse/opensearch-neural-sparse-encoding-v1"

MODEL_VERSIONS = {
    VECTOR_MODEL: "1.0.2",
    RERANK_MODEL: "1.0.2",
    SPARSE_MODEL: "1.0.1",
}


# ---------------------------------------------------------------------------
# Shared steps
# ---------------------------------------------------------------------------

def ml_settings():
    """Let ML models run on this single node, with relaxed memory checks."""
    client.transport.perform_request("PUT", "/_cluster/settings", body={
        "persistent": {
            "plugins.ml_commons.only_run_on_ml_node": "false",
            "plugins.ml_commons.model_access_control_enabled": "true",
            "plugins.ml_commons.native_memory_threshold": "99",
            "plugins.ml_commons.jvm_heap_memory_threshold": "100",
        }
    })
    print("ML cluster settings: done")


def deploy_model(name):
    """Register and deploy a pretrained model, unless it's already there. Returns the model ID."""
    resp = client.transport.perform_request("POST", "/_plugins/_ml/models/_search", body={
        "size": 10,
        "query": {"bool": {
            "must": [{"term": {"name.keyword": name}}],
            "must_not": {"exists": {"field": "chunk_number"}},
        }},
    })
    hits = resp["hits"]["hits"]
    deployed = [h for h in hits if h["_source"]["model_state"] == "DEPLOYED"]

    if deployed:
        model_id = deployed[0]["_id"]
        print(f"{name}: already deployed ({model_id})")
        return model_id

    if hits:
        # Registered but not deployed (for example after a restart): deploy it.
        model_id = hits[0]["_id"]
        if hits[0]["_source"]["model_state"] != "DEPLOYING":
            client.transport.perform_request("POST", f"/_plugins/_ml/models/{model_id}/_deploy")
        print(f"{name}: deploying ({model_id})")
    else:
        # Not registered yet: register and deploy it.
        resp = client.transport.perform_request(
            "POST", "/_plugins/_ml/models/_register",
            params={"deploy": "true"},
            body={"name": name, "version": MODEL_VERSIONS[name], "model_format": "TORCH_SCRIPT"},
        )
        task_id = resp["task_id"]
        print(f"{name}: registering")
        while True:
            task = client.transport.perform_request("GET", f"/_plugins/_ml/tasks/{task_id}")
            if task["state"] in ("COMPLETED", "FAILED"):
                break
            time.sleep(5)
        if task["state"] == "FAILED":
            raise RuntimeError(f"Register failed: {task.get('error')}")
        model_id = task["model_id"]

    # Wait until the model is deployed
    while True:
        model = client.transport.perform_request("GET", f"/_plugins/_ml/models/{model_id}")
        if model["model_state"] in ("DEPLOYED", "DEPLOY_FAILED"):
            break
        time.sleep(5)
    if model["model_state"] == "DEPLOY_FAILED":
        raise RuntimeError("Deploy failed. Check memory or the container logs.")

    print(f"{name}: deployed ({model_id})")
    return model_id


def create_index(name, body):
    """Create an index, unless it already exists."""
    if client.indices.exists(index=name):
        print(f"Index {name}: already exists")
    else:
        client.transport.perform_request("PUT", f"/{name}", body=body)
        print(f"Index {name}: created")


def reindex(dest, batch_size):
    """Copy every movie from tmdb into dest, unless the counts already match."""
    client.indices.refresh(index=dest)
    total = client.count(index="tmdb")["count"]
    if client.count(index=dest)["count"] == total:
        print(f"Reindex tmdb -> {dest}: already done ({total} docs)")
        return

    resp = client.transport.perform_request(
        "POST", "/_reindex",
        params={"wait_for_completion": "false"},
        body={"source": {"index": "tmdb", "size": batch_size}, "dest": {"index": dest}},
    )
    task_id = resp["task"]
    print(f"Reindex tmdb -> {dest}: started (this takes a few minutes)")
    while True:
        task = client.transport.perform_request("GET", f"/_tasks/{task_id}")
        if task["completed"]:
            break
        status = task["task"]["status"]
        print(f"  {status['created'] + status['updated']} / {total}")
        time.sleep(15)

    failures = task.get("response", {}).get("failures", [])
    if failures:
        raise RuntimeError(f"Reindex had failures, the first one: {failures[0]}")
    client.indices.refresh(index=dest)
    print(f"Reindex tmdb -> {dest}: done ({client.count(index=dest)['count']} docs)")


# ---------------------------------------------------------------------------
# One function per experiment
# ---------------------------------------------------------------------------

def setup_vector():
    """Embedding model, ingest pipeline, tmdb_vector index, reindex, tmdb-neural search pipeline."""
    print("\n=== Vector search ===")
    ml_settings()
    model_id = deploy_model(VECTOR_MODEL)

    client.transport.perform_request("PUT", "/_ingest/pipeline/tmdb-embedding", body={
        "description": "Embed title + overview",
        "processors": [
            {"set": {"field": "embedding_text", "value": "{{title}}. {{overview}}"}},
            {"text_embedding": {"model_id": model_id, "field_map": {"embedding_text": "embedding"}}},
        ],
    })
    print("Ingest pipeline tmdb-embedding: done")

    create_index("tmdb_vector", {
        "settings": {"index": {
            "knn": True,
            "default_pipeline": "tmdb-embedding",
            "number_of_shards": 1,
            "number_of_replicas": 0,
        }},
        "mappings": {"properties": {
            "title":          {"type": "text", "analyzer": "english"},
            "overview":       {"type": "text", "analyzer": "english"},
            "tagline":        {"type": "text", "analyzer": "english"},
            "cast":           {"type": "text"},
            "directors":      {"type": "text"},
            "genres":         {"type": "keyword"},
            "release_date":   {"type": "date"},
            "vote_average":   {"type": "float"},
            "vote_count":     {"type": "integer"},
            "embedding_text": {"type": "text", "index": False},
            "embedding": {
                "type": "knn_vector",
                "dimension": 384,
                "method": {
                    "name": "hnsw",
                    "engine": "faiss",
                    "space_type": "l2",
                    "parameters": {"m": 16, "ef_construction": 128},
                },
            },
        }},
    })

    reindex("tmdb_vector", batch_size=200)

    client.transport.perform_request("PUT", "/_search/pipeline/tmdb-neural", body={
        "request_processors": [
            {"neural_query_enricher": {"default_model_id": model_id}}
        ],
    })
    client.transport.perform_request("PUT", "/tmdb_vector/_settings", body={
        "index.search.default_pipeline": "tmdb-neural",
    })
    print("Search pipeline tmdb-neural: done (default for tmdb_vector)")
    return model_id


def setup_hybrid():
    """Everything for vector search, plus the tmdb-hybrid search pipeline."""
    model_id = setup_vector()
    print("\n=== Hybrid search ===")

    client.transport.perform_request("PUT", "/_search/pipeline/tmdb-hybrid", body={
        "request_processors": [
            {"neural_query_enricher": {"default_model_id": model_id}}
        ],
        "phase_results_processors": [
            {"normalization-processor": {
                "normalization": {"technique": "min_max"},
                "combination": {"technique": "arithmetic_mean", "parameters": {"weights": [0.3, 0.7]}},
            }}
        ],
    })
    print("Search pipeline tmdb-hybrid: done")
    return model_id


def setup_rerank():
    """Everything for hybrid search, plus the cross-encoder and the tmdb-rerank search pipeline."""
    vector_model_id = setup_hybrid()
    print("\n=== Reranking ===")
    rerank_model_id = deploy_model(RERANK_MODEL)

    client.transport.perform_request("PUT", "/_search/pipeline/tmdb-rerank", body={
        "request_processors": [
            {"neural_query_enricher": {"default_model_id": vector_model_id}}
        ],
        "phase_results_processors": [
            {"normalization-processor": {
                "normalization": {"technique": "min_max"},
                "combination": {"technique": "arithmetic_mean", "parameters": {"weights": [0.3, 0.7]}},
            }}
        ],
        "response_processors": [
            {"rerank": {
                "ml_opensearch": {"model_id": rerank_model_id},
                "context": {"document_fields": ["title", "overview"]},
            }}
        ],
    })
    print("Search pipeline tmdb-rerank: done")


def setup_sparse():
    """Sparse model, ingest pipeline, tmdb_sparse index, reindex."""
    print("\n=== Neural sparse search ===")
    ml_settings()
    sparse_model_id = deploy_model(SPARSE_MODEL)

    client.transport.perform_request("PUT", "/_ingest/pipeline/tmdb-sparse", body={
        "processors": [
            {"set": {"field": "embedding_text", "value": "{{title}}. {{overview}}"}},
            {"sparse_encoding": {
                "model_id": sparse_model_id,
                "field_map": {"embedding_text": "sparse_embedding"},
            }},
        ],
    })
    print("Ingest pipeline tmdb-sparse: done")

    create_index("tmdb_sparse", {
        "settings": {"index": {
            "default_pipeline": "tmdb-sparse",
            "number_of_shards": 1,
            "number_of_replicas": 0,
        }},
        "mappings": {"properties": {
            "title":            {"type": "text", "analyzer": "english"},
            "overview":         {"type": "text", "analyzer": "english"},
            "sparse_embedding": {"type": "rank_features"},
        }},
    })

    reindex("tmdb_sparse", batch_size=50)


# ---------------------------------------------------------------------------

STEPS = {
    "vector": setup_vector,
    "hybrid": setup_hybrid,
    "rerank": setup_rerank,
    "sparse": setup_sparse,
}

if __name__ == "__main__":
    choice = sys.argv[1] if len(sys.argv) > 1 else ""

    if choice == "all":
        setup_rerank()
        setup_sparse()
    elif choice in STEPS:
        STEPS[choice]()
    else:
        print(__doc__)
        sys.exit(1)

    print("\nSetup complete.")
