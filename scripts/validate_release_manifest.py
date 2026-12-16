"""Command-line entry point for strict Stage 1B release validation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.release_manifest import ManifestError, validate_release


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--trusted-origin", type=Path, required=True)
    parser.add_argument("--authorized-image-repository", required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest, origin = validate_release(
            args.manifest,
            args.trusted_origin,
            image_repository=args.authorized_image_repository,
        )
    except ManifestError as exc:
        print(f"release validation failed: {exc}")
        return 1
    print(
        "release manifest validated: "
        f"{manifest.image_reference} from publishing run "
        f"{origin.run_id}/{origin.run_attempt}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
