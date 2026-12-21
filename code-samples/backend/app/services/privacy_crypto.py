# -*- coding: utf-8 -*-
""" 隐私加密工具 —— AES-GCM；config.PRIVACY_ENCRYPT_KEY 留空时自动走明文 fallback。"""
from __future__ import annotations
import os
import base64
from typing import Optional

_KEY: Optional[bytes] = None


def _get_key() -> Optional[bytes]:
    global _KEY
    if _KEY is None:
        from ..config import settings
        k = (settings.PRIVACY_ENCRYPT_KEY or "").strip()
        if not k:
            return None
        # accepts 32-byte hex (64 chars) OR raw 32-byte
        if len(k) == 64 and all(c in "0123456789abcdefABCDEF" for c in k):
            _KEY = bytes.fromhex(k)
        else:
            _KEY = k.encode("utf-8")[:32].ljust(32, b"\x00")
    return _KEY


def encrypt(plaintext: str) -> str:
    """ 返回 base64 密文（带 nonce 前缀）；无 key 时返回原文 + 明文标记"""
    key = _get_key()
    if not key:
        # 明文模式：加前缀 __PLAIN__ 便于后续识别
        return f"__PLAIN__{plaintext}"
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        nonce = os.urandom(12)
        ct = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
        return base64.b64encode(nonce + ct).decode("ascii")
    except ImportError:
        # cryptography 未装 → 降级为可逆 XOR（仅开发用）
        kw = key[:16]
        raw = plaintext.encode("utf-8")
        out = bytes(b ^ kw[i % len(kw)] for i, b in enumerate(raw))
        return "__XOR__" + base64.b64encode(out).decode("ascii")


def decrypt(ciphertext: Optional[str]) -> str:
    """ 还原；明文字段或空值安全返回"""
    if not ciphertext:
        return ""
    if ciphertext.startswith("__PLAIN__"):
        return ciphertext[len("__PLAIN__"):]
    if ciphertext.startswith("__XOR__"):
        key = _get_key()
        if not key:
            return ciphertext
        kw = key[:16]
        raw = base64.b64decode(ciphertext[len("__XOR__"):])
        return bytes(b ^ kw[i % len(kw)] for i, b in enumerate(raw)).decode("utf-8", errors="ignore")
    key = _get_key()
    if not key:
        return ciphertext  # 无 key 但字段又不是明文标记 → 原样返回（不破坏）
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        blob = base64.b64decode(ciphertext)
        nonce, ct = blob[:12], blob[12:]
        return AESGCM(key).decrypt(nonce, ct, None).decode("utf-8", errors="ignore")
    except Exception as e:
        print(f"[privacy] decrypt failed (return raw): {e}")
        return ciphertext
