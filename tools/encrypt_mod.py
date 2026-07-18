#!/usr/bin/env python3
import argparse
import base64
import hashlib
import json
import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Encrypt a mod jar for Ownage loader distribution."
    )
    parser.add_argument("source", help="Path to the source .jar file")
    parser.add_argument(
        "-o",
        "--output",
        help="Path to write the encrypted file. Defaults to <source>.enc",
    )
    parser.add_argument(
        "--download-name",
        help="Runtime file name the loader should restore after decryption. Defaults to the source file name.",
    )
    parser.add_argument(
        "--source-url",
        help="Optional direct download URL. If provided, the script prints a ready-to-paste /setmod payload line.",
    )
    args = parser.parse_args()

    source_path = Path(args.source).resolve()
    if not source_path.is_file():
        raise SystemExit(f"Source file not found: {source_path}")

    output_path = (
        Path(args.output).resolve()
        if args.output
        else source_path.with_suffix(source_path.suffix + ".enc")
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)

    plaintext = source_path.read_bytes()
    key = secrets.token_bytes(32)
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, None)
    output_path.write_bytes(ciphertext)

    metadata = {
        "algorithm": "aes-256-gcm",
        "source_file": str(source_path),
        "encrypted_file": str(output_path),
        "download_name": args.download_name or source_path.name,
        "plaintext_sha256": sha256_hex(plaintext),
        "ciphertext_sha256": sha256_hex(ciphertext),
        "plaintext_size": len(plaintext),
        "ciphertext_size": len(ciphertext),
        "key_b64": b64(key),
        "nonce_b64": b64(nonce),
    }

    print(json.dumps(metadata, ensure_ascii=True, indent=2))

    if args.source_url:
        payload = " | ".join(
            [
                args.source_url,
                metadata["download_name"],
                metadata["key_b64"],
                metadata["nonce_b64"],
                metadata["plaintext_sha256"],
                metadata["ciphertext_sha256"],
                str(metadata["plaintext_size"]),
                str(metadata["ciphertext_size"]),
            ]
        )
        print()
        print("Paste this into the Telegram admin /setmod flow:")
        print(payload)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
