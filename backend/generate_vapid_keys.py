import argparse
import base64

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid


def _base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def main() -> None:
    argparse.ArgumentParser(
        description="Generate one Web Push VAPID key pair for WorkConnect."
    ).parse_args()
    vapid = Vapid()
    vapid.generate_keys()
    private_key = vapid.private_key.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_key = vapid.public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    print("VAPID_PUBLIC_KEY=" + _base64url(public_key))
    print("VAPID_PRIVATE_KEY=" + _base64url(private_key))
    print("VAPID_SUBJECT=mailto:replace-with-monitored-email")


if __name__ == "__main__":
    main()
