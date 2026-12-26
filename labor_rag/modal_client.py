"""Modal client for the account named in Settings, shared by embedding and OCR."""
from functools import lru_cache


@lru_cache(maxsize=4)
def _client(token_id: str, token_secret: str):
    import modal

    return modal.Client.from_credentials(token_id, token_secret)


def modal_client(settings):
    """A client for MODAL_TOKEN_ID / MODAL_TOKEN_SECRET, or None to let Modal use
    its own configuration (environment, then the active `modal setup` profile)."""
    if settings.MODAL_TOKEN_ID and settings.MODAL_TOKEN_SECRET:
        return _client(settings.MODAL_TOKEN_ID, settings.MODAL_TOKEN_SECRET)
    return None
