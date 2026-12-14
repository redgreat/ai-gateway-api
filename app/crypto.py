"""加密与哈希：渠道凭据 AES-256-GCM、API Key HMAC-SHA256、Key 明文生成。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_NONCE_LEN = 12


def decode_master_key(encoded: str) -> bytes:
    """base64 编码的 32 字节主密钥。"""
    raw = base64.b64decode(encoded)
    if len(raw) != 32:
        raise ValueError("channel_secret_key 必须是 base64 编码的 32 字节密钥")
    return raw


def encrypt_secret(plaintext: str, master_key: bytes, *, key_version: int = 1) -> bytes:
    """AES-256-GCM：nonce‖密文‖tag。"""
    nonce = os.urandom(_NONCE_LEN)
    aad = f"v{key_version}".encode()
    ciphertext = AESGCM(master_key).encrypt(nonce, plaintext.encode("utf-8"), aad)
    return nonce + ciphertext


def decrypt_secret(blob: bytes, master_key: bytes, *, key_version: int = 1) -> str:
    nonce, ciphertext = blob[:_NONCE_LEN], blob[_NONCE_LEN:]
    aad = f"v{key_version}".encode()
    return AESGCM(master_key).decrypt(nonce, ciphertext, aad).decode("utf-8")


def secret_fingerprint(plaintext: str) -> str:
    """展示用指纹：…末4位#sha256前8位。"""
    digest = hashlib.sha256(plaintext.encode()).hexdigest()[:8]
    tail = plaintext[-4:] if len(plaintext) >= 4 else "????"
    return f"…{tail}#{digest}"


def hash_api_key(plaintext: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), plaintext.encode(), hashlib.sha256).hexdigest()


def generate_api_key(prefix: str = "sk-gw") -> str:
    """生成 API Key 明文：`sk-gw-` + 40 位 urlsafe 随机。只在创建时返回一次。"""
    return f"{prefix}-{secrets.token_urlsafe(32)}"


def key_prefix_of(plaintext: str) -> str:
    """明文前 12 位（展示与日志）。"""
    return plaintext[:12]
