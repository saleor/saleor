import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


@pytest.fixture
def google_service_account_file(tmp_path):
    """Create service-account files with a real, disposable signing key."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_key_pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()

    def create_file(name="webhooks"):
        path = tmp_path / f"{name}.json"
        path.write_text(
            json.dumps(
                {
                    "type": "service_account",
                    "project_id": "test-project",
                    "private_key_id": "test-key",
                    "private_key": private_key_pem,
                    "client_email": f"{name}@example.com",
                    "token_uri": "https://oauth2.example.com/token",
                }
            )
        )
        return path

    return create_file
