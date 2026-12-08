"""
Thin provider subclasses for every service that exposes an OpenAI-compatible API.
Each class only overrides the default base_url and default model — all HTTP logic
lives in the parent OpenAIChatProvider / OpenAIEmbeddingProvider.
"""
from .openai_provider import OpenAIChatProvider, OpenAIEmbeddingProvider


# ── Chat providers ─────────────────────────────────────────────────────────────

class DeepSeekChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='deepseek-v4-flash', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.deepseek.com/v1')


class GoogleChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='gemini-2.0-flash', base_url=''):
        super().__init__(api_key, model, base_url or 'https://generativelanguage.googleapis.com/v1beta/openai')


class QwenChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='qwen-max', base_url=''):
        super().__init__(api_key, model, base_url or 'https://dashscope.aliyuncs.com/compatible-mode/v1')


class KimiChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='moonshot-v1-128k', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.moonshot.cn/v1')


class GlmChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='glm-4.5-flash', base_url=''):
        super().__init__(api_key, model, base_url or 'https://open.bigmodel.cn/api/paas/v4')


class OpenRouterChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='openrouter/auto', base_url=''):
        super().__init__(api_key, model, base_url or 'https://openrouter.ai/api/v1')

    def chat(self, messages: list, **kwargs) -> str:
        # web_search={'max_results': n}: OpenRouter's web plugin fetches results for the
        # request and adds them to the model's context (charged per request).
        web_search = kwargs.pop('web_search', None)
        if web_search:
            kwargs['plugins'] = [{'id': 'web', 'max_results': int(web_search.get('max_results', 3))}]
        return super().chat(messages, **kwargs)

    def list_models_with_metadata(self) -> list:
        """Return model IDs with the pricing published by OpenRouter."""
        response = self.session.get(f'{self.base_url}/models', timeout=10)
        response.raise_for_status()
        rows = []
        for model in response.json().get('data', []):
            model_id = model.get('id')
            if not model_id:
                continue
            pricing = model.get('pricing') or {}
            try:
                input_cost = float(pricing['prompt']) * 1_000_000
                output_cost = float(pricing['completion']) * 1_000_000
            except (KeyError, TypeError, ValueError):
                input_cost = output_cost = None
            rows.append({
                'id': model_id,
                'input_cost_per_million': round(input_cost, 4) if input_cost is not None else None,
                'output_cost_per_million': round(output_cost, 4) if output_cost is not None else None,
            })
        return sorted(rows, key=lambda row: row['id'])

    def fetch_metadata(self) -> dict:
        """Fetch OpenRouter-published model pricing and current key usage.

        OpenRouter's key endpoint exposes spending/credit data, not reliable model
        RPM, TPM, or concurrency limits. Its documented rate-limit field is
        deprecated, so it is returned as account feedback rather than capacity.
        """
        model = next((row for row in self.list_models_with_metadata() if row['id'] == self.model), None)
        metadata = {}
        if model:
            if model['input_cost_per_million'] is not None:
                metadata['input_cost_per_million'] = model['input_cost_per_million']
            if model['output_cost_per_million'] is not None:
                metadata['output_cost_per_million'] = model['output_cost_per_million']

        account_metadata = {}
        try:
            key_response = self.session.get(f'{self.base_url}/key', timeout=10)
            key_response.raise_for_status()
            key = key_response.json().get('data') or {}
            account_metadata = {
                'limit': key.get('limit'),
                'limit_remaining': key.get('limit_remaining'),
                'limit_reset': key.get('limit_reset'),
                'usage_daily': key.get('usage_daily'),
                'usage_monthly': key.get('usage_monthly'),
                'rate_limit_requests': (key.get('rate_limit') or {}).get('requests'),
            }
        except Exception as exc:
            account_metadata = {'fetch_error': friendly_error(exc)}

        return {
            'metadata': metadata,
            'account_metadata': account_metadata,
            'detail': (
                'OpenRouter model pricing was fetched. Key credit and usage are shown below. '
                'OpenRouter does not publish usable model RPM, TPM, or concurrency values here; '
                'its key rate-limit field is deprecated and is not used for routing capacity.'
            ),
        }


class GroqChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='llama-3.3-70b-versatile', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.groq.com/openai/v1')


class MistralChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='mistral-large-latest', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.mistral.ai/v1')


class GrokChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='grok-3-mini', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.x.ai/v1')


class PerplexityChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='sonar-pro', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.perplexity.ai')


class TogetherChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='meta-llama/Llama-3.3-70B-Instruct-Turbo', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.together.xyz/v1')


class CohereChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='command-r-plus-08-2024', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.cohere.com/compatibility/v1')


class LMStudioChatProvider(OpenAIChatProvider):
    def __init__(self, api_key='', model='local-model', base_url=''):
        super().__init__(api_key or 'lm-studio', model, base_url or 'http://localhost:1234/v1')

    def chat(self, messages: list, **kwargs) -> str:
        template = kwargs.pop('chat_template_kwargs', None)
        if template is None or 'enable_thinking' not in template:
            return super().chat(messages, **kwargs)
        # LM Studio documents reasoning on its native API, not on the OpenAI
        # chat-completions endpoint. Do not silently discard chat history or options.
        if set(template) != {'enable_thinking'}:
            raise ValueError('LM Studio thinking control does not support other template options.')
        system = [m['content'] for m in messages if m.get('role') == 'system']
        other = [m for m in messages if m.get('role') != 'system']
        if len(other) != 1 or other[0].get('role') != 'user' or not isinstance(other[0].get('content'), str) or any(not isinstance(s, str) for s in system):
            raise ValueError('LM Studio thinking control currently supports a single text user message and optional system messages.')
        timeout = kwargs.pop('request_timeout', 60)
        if kwargs.pop('web_search', None):
            raise ValueError('Web search is not supported by the LM Studio thinking control.')
        body = {'model': self.model, 'input': other[0]['content'],
                'reasoning': 'on' if template['enable_thinking'] else 'off', 'store': False}
        if system:
            body['system_prompt'] = '\n\n'.join(system)
        if 'temperature' in kwargs:
            body['temperature'] = kwargs.pop('temperature')
        if 'max_tokens' in kwargs:
            body['max_output_tokens'] = kwargs.pop('max_tokens')
        if kwargs:
            raise ValueError('LM Studio thinking control does not support these request options: ' + ', '.join(sorted(kwargs)))
        if not self.base_url.endswith('/v1'):
            raise ValueError('LM Studio base URL must end in /v1 for thinking control.')
        resp = self.session.post(self.base_url[:-3] + '/api/v1/chat', json=body, timeout=timeout)
        resp.raise_for_status()
        parts = [part.get('content', '') for part in resp.json().get('output', []) if part.get('type') == 'message']
        if not parts:
            raise ValueError('LM Studio returned no final message for the selected thinking setting.')
        return '\n'.join(parts)

    def list_models(self) -> list:
        resp = self.session.get(f'{self.base_url}/models', timeout=10)
        resp.raise_for_status()
        return sorted(m['id'] for m in resp.json().get('data', []))


class OtherOpenAICompatibleChatProvider(OpenAIChatProvider):
    def __init__(self, api_key, model='custom-model', base_url=''):
        if not base_url:
            raise ValueError('Base URL is required for Other OpenAI-compatible chat providers.')
        super().__init__(api_key, model, base_url)


# ── Embedding providers ────────────────────────────────────────────────────────

class GoogleEmbeddingProvider(OpenAIEmbeddingProvider):
    def __init__(self, api_key, model='text-embedding-004', base_url=''):
        super().__init__(api_key, model, base_url or 'https://generativelanguage.googleapis.com/v1beta/openai')


class MistralEmbeddingProvider(OpenAIEmbeddingProvider):
    def __init__(self, api_key, model='mistral-embed', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.mistral.ai/v1')


class CohereEmbeddingProvider(OpenAIEmbeddingProvider):
    def __init__(self, api_key, model='embed-v4', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.cohere.com/compatibility/v1')


class JinaEmbeddingProvider(OpenAIEmbeddingProvider):
    def __init__(self, api_key, model='jina-embeddings-v3', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.jina.ai/v1')


class TogetherEmbeddingProvider(OpenAIEmbeddingProvider):
    def __init__(self, api_key, model='togethercomputer/m2-bert-80M-8k-retrieval', base_url=''):
        super().__init__(api_key, model, base_url or 'https://api.together.xyz/v1')


class LMStudioEmbeddingProvider(OpenAIEmbeddingProvider):
    def __init__(self, api_key='', model='local-embedding-model', base_url=''):
        super().__init__(api_key or 'lm-studio', model, base_url or 'http://localhost:1234/v1')

    def list_models(self) -> list:
        resp = self.session.get(f'{self.base_url}/models', timeout=10)
        resp.raise_for_status()
        return sorted(m['id'] for m in resp.json().get('data', []))


class OtherOpenAICompatibleEmbeddingProvider(OpenAIEmbeddingProvider):
    def __init__(self, api_key, model='custom-embedding-model', base_url=''):
        if not base_url:
            raise ValueError('Base URL is required for Other OpenAI-compatible embedding providers.')
        super().__init__(api_key, model, base_url)
