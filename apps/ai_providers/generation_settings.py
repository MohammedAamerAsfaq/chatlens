"""Apply explicitly configured generation options to provider calls."""


def apply_generation_settings(config, kwargs):
    options = dict(kwargs)
    settings = config.extra_config or {}
    temperature = settings.get('generation_temperature')
    if temperature is not None:
        options['temperature'] = temperature
    max_tokens = settings.get('generation_max_tokens')
    if max_tokens is not None:
        existing = options.get('max_tokens')
        options['max_tokens'] = min(existing, max_tokens) if existing is not None else max_tokens
    thinking = settings.get('generation_thinking')
    if thinking is not None and config.provider == 'lm_studio':
        options['chat_template_kwargs'] = {**options.get('chat_template_kwargs', {}), 'enable_thinking': thinking}
    return options
