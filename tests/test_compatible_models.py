"""Exercise the same model factory used by the local PosterAgent pipeline."""

import os
from unittest import TestCase
from unittest.mock import patch

import httpx
from openai import APIStatusError

from camel.models import ModelFactory
from camel.types import ModelPlatformType


def compatible(model, **kwargs):
    return ModelFactory.create(
        model_platform=ModelPlatformType.OPENAI_COMPATIBLE_MODEL,
        model_type=model,
        **kwargs,
    )


class CompatibleModelTest(TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            'OPENAI_API_KEY': 'ordinary',
            'OPENAI_BASE_URL': 'https://ordinary.invalid/v1',
            'OPENAI_ORG_ID': 'other-org',
            'OPENAI_PROJECT_ID': 'other-project',
            'OPENAI_COMPATIBLE_BASE_URL': 'https://gateway.invalid/prefix/v1/',
            'OPENAI_COMPATIBLE_API_KEY': 'separate',
            'OPENAI_COMPATIBLE_TEXT_MODEL': 'vendor/text',
            'OPENAI_COMPATIBLE_VISION_MODEL': 'vendor/vision',
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_agents_use_separate_settings_and_real_model_ids(self):
        for role in ('text', 'vision'):
            with self.subTest(role=role):
                model = compatible('compatible-' + role)
                client = model._client
                self.addCleanup(client.close)
                self.assertEqual(str(client.base_url), 'https://gateway.invalid/prefix/v1/')
                self.assertEqual(client.api_key, 'separate')
                self.assertIsNone(client.organization)
                self.assertIsNone(client.project)
                with patch.object(client.chat.completions, 'create') as create:
                    model.run([])
                create.assert_called_once_with(messages=[], model='vendor/' + role)

    def test_missing_setting_fails_before_client_creation(self):
        for field in ('API_KEY', 'BASE_URL', 'TEXT_MODEL'):
            key = 'OPENAI_COMPATIBLE_' + field
            with self.subTest(field=field), patch.dict(os.environ, {key: '  '}):
                with patch('camel.models.openai_compatible_model.OpenAI') as client:
                    with self.assertRaisesRegex(ValueError, key):
                        compatible('compatible-text')
                    client.assert_not_called()

    def test_invalid_root_does_not_default_to_openai(self):
        for root in ('gateway.invalid', 'https://', 'https://gateway.invalid/?q=1'):
            with self.subTest(root=root), patch.dict(
                os.environ, {'OPENAI_COMPATIBLE_BASE_URL': root}
            ):
                with self.assertRaisesRegex(ValueError, 'OPENAI_COMPATIBLE_BASE_URL'):
                    compatible('compatible-vision')

    def test_no_sdk_redirect_or_retry_for_selected_provider(self):
        model = compatible('compatible-text')
        self.addCleanup(model._client.close)

        for status in (307, 503):
            def respond(request):
                return httpx.Response(status, headers={'Location': 'https://other.invalid'})

            with self.subTest(status=status), patch.object(
                httpx.HTTPTransport, 'handle_request', side_effect=respond
            ) as send:
                with self.assertRaises(APIStatusError) as error:
                    model.run([{'role': 'user', 'content': 'synthetic paper'}])
                self.assertEqual(error.exception.status_code, status)
                send.assert_called_once()

    def test_other_models_keep_their_existing_endpoint(self):
        for kwargs, key, url in (
            ({}, 'ordinary', 'https://ordinary.invalid/v1/'),
            ({'api_key': 'custom', 'url': 'https://custom.invalid/v1'}, 'custom', 'https://custom.invalid/v1/'),
        ):
            with self.subTest(key=key):
                client = compatible('other-model', **kwargs)._client
                self.addCleanup(client.close)
                self.assertEqual(client.api_key, key)
                self.assertEqual(str(client.base_url), url)
