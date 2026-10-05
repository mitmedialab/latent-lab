def mapping_to_dict(mapping):
    """Convert a mapping object to a dictionary."""
    return {key: mapping[key] for key in mapping}


# Dataset-row columns that are secrets at rest and must never leave the
# server, regardless of who is asking.
_SENSITIVE_KEYS = [
    "api_key",
    "password",
    "webhook_secret",
    "auth_secret_ciphertext",
    "auth_secret_name",  # legacy; pre-PAT-redesign rows
]


def _redact_settings(settings):
    """Strip secret-flagged pipeline settings (per-user provider API keys
    seeded by ADR-056) from a dataset.settings dict before serving it."""
    if not isinstance(settings, dict):
        return settings
    try:
        from shared.ai_client.settings_schema import secret_keys

        secrets = secret_keys()
    except Exception:
        secrets = {
            "openai_api_key",
            "anthropic_api_key",
            "azure_openai_api_key",
            "cohere_api_key",
            "huggingface_api_token",
        }
    return {k: v for k, v in settings.items() if k not in secrets}


def public_mapping_to_dict(mapping):
    """Convert a mapping object to a dictionary, excluding sensitive keys."""
    result = {key: mapping[key] for key in mapping if key not in _SENSITIVE_KEYS}
    if "settings" in result:
        result["settings"] = _redact_settings(result["settings"])
    return result
