"""LLM access. Real Azure OpenAI via LangChain when configured; otherwise agents use their
clearly-labelled local demo heuristics (no Azure call is made or implied)."""
from functools import lru_cache
from . import config


class DemoMode(Exception):
    pass


@lru_cache(maxsize=4)
def _chat_client(endpoint, api_key, api_version, deployment):
    from langchain_openai import AzureChatOpenAI
    return AzureChatOpenAI(azure_endpoint=endpoint, api_key=api_key,
                           api_version=api_version, azure_deployment=deployment, temperature=0,
                           timeout=60, max_retries=2)


def _chat():
    return _chat_client(config.AOAI_ENDPOINT, config.AOAI_KEY, config.AOAI_VERSION, config.AOAI_CHAT)


@lru_cache(maxsize=4)
def _embedding_client(endpoint, api_key, api_version, deployment, dimensions):
    from langchain_openai import AzureOpenAIEmbeddings
    embedding_args = {
        "azure_endpoint": endpoint,
        "api_key": api_key,
        "api_version": api_version,
        "azure_deployment": deployment,
        "chunk_size": 16,
        "request_timeout": 30,
        "max_retries": 2,
    }
    if deployment.lower().startswith("text-embedding-3-"):
        embedding_args["dimensions"] = dimensions
    return AzureOpenAIEmbeddings(**embedding_args)


def _embeddings():
    return _embedding_client(
        config.AOAI_ENDPOINT, config.AOAI_KEY, config.AOAI_VERSION, config.AOAI_EMBED, config.EMBED_DIMS
    )


def structured(system: str, user: str, schema):
    if config.LLM_DEMO_MODE:
        raise DemoMode()
    return _chat().with_structured_output(schema).invoke([("system", system), ("user", user)])


def text(system: str, user: str) -> str:
    if config.LLM_DEMO_MODE:
        raise DemoMode()
    return _chat().invoke([("system", system), ("user", user)]).content


def embed(texts: list[str]) -> list[list[float]]:
    return _embeddings().embed_documents(texts)


def mode_label() -> dict:
    return {"llm": "demo" if config.LLM_DEMO_MODE else "azure-openai", "search": "demo" if config.SEARCH_DEMO_MODE else config.VECTOR_BACKEND,
            "embeddings": "azure-openai" if config.EMBEDDINGS_ENABLED else "off (keyword search only)",
            "extraction": "azure-document-intelligence" if config.DOCINTEL_ENABLED else "local-parsers"}
