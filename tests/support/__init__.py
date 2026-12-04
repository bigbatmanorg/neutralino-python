def sdk_bundle_bytes() -> bytes:
    """A genuine neu-packed resources.neu with an SDK-compatible config
    (tests/fixtures/bundles/sdk.neu, backend id config.BUNDLE_EXTENSION_ID)."""
    from pathlib import Path

    return (Path(__file__).parents[1] / "fixtures" / "bundles" / "sdk.neu").read_bytes()
